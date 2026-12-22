import csv
import io
from datetime import timedelta
from functools import wraps

import segno
from django.contrib import messages
from django.contrib.auth.decorators import login_required
from django.contrib.auth.views import LoginView
from django.core.exceptions import PermissionDenied
from django.core.paginator import Paginator
from django.db.models import Count, ProtectedError, Q, Sum
from django.http import Http404, HttpResponse, HttpResponseBadRequest
from django.shortcuts import get_object_or_404, redirect, render
from django.urls import reverse
from django.utils import timezone
from django.utils.dateparse import parse_date
from django.utils.http import url_has_allowed_host_and_scheme
from django.views.decorators.http import require_POST

from . import services, throttle
from .forms import (CategoryForm, ClosureForm, DishForm, HoursFormSet, LocaleForm, LoginForm, PriceForm, ReplyForm, StaffBookingForm)
from .models import WEEKDAYS, Booking, Category, Closure, Dish, Locale, Message, OpeningHours, Review

Status = Booking.Status


def staff(view):
    @wraps(view)
    @login_required
    def wrapper(request, *args, **kwargs):
        if not request.user.is_staff:
            raise PermissionDenied
        return view(request, *args, **kwargs)
    return wrapper


def back(request, default, *args):
    target = request.POST.get('next', '')
    if url_has_allowed_host_and_scheme(target, allowed_hosts={request.get_host()}, require_https=request.is_secure()):
        return redirect(target)
    return redirect(default, *args)


class Login(LoginView):
    template_name = 'gestione/login.html'
    authentication_form = LoginForm

    def post(self, request, *args, **kwargs):
        if throttle.blocked(request, **throttle.LOGIN):
            form = self.get_form()
            form.errors['__all__'] = form.error_class(['Troppi tentativi: riprova tra 15 minuti.'])
            return self.render_to_response(self.get_context_data(form=form), status=429)
        return super().post(request, *args, **kwargs)


def with_no_shows(bookings):
    """Aggiunge quante volte lo stesso numero non si è presentato in passato."""
    bookings = list(bookings)
    counts = dict(Booking.objects.filter(phone__in={b.phone for b in bookings if b.phone}, status=Status.NO_SHOW)
                  .order_by().values_list('phone').annotate(n=Count('pk')))
    for booking in bookings:
        booking.no_shows = counts.get(booking.phone, 0) - (booking.status == Status.NO_SHOW)
    return bookings


@staff
def dashboard(request):
    locale, today = Locale.load(), timezone.localdate()
    bookings = with_no_shows(Booking.objects.filter(date=today))
    active = [b for b in bookings if b.is_active]
    load = []
    for hours in services.hours_on(today):
        for start in range(hours.start, min(hours.end, 1440), 60):
            covers = services.peak_covers(active, start, 60)
            load.append({'label': f'{start // 60:02d}:{start % 60:02d}', 'covers': covers})
    since = today - timedelta(days=30)
    month = Booking.objects.filter(date__gte=since, date__lt=today)
    count = {row['status']: row for row in month.order_by().values('status').annotate(n=Count('pk'), covers=Sum('covers'))}
    arrived, missing = count.get(Status.ARRIVED, {}), count.get(Status.NO_SHOW, {})
    seen = arrived.get('n', 0) + missing.get('n', 0)
    weekdays = [0] * 7
    for day, covers in month.filter(status=Status.ARRIVED).order_by().values_list('date').annotate(c=Sum('covers')):
        weekdays[day.weekday()] += covers
    return render(request, 'gestione/dashboard.html', {
        'today': today, 'bookings': bookings, 'covers': sum(b.covers for b in active), 'load': load,
        'pending': with_no_shows(Booking.objects.filter(status=Status.PENDING, date__gte=today)[:20]),
        'month': {'bookings': sum(row['n'] for row in count.values()), 'covers': arrived.get('covers', 0),
                  'no_show': round(100 * missing.get('n', 0) / seen) if seen else None},
        'weekdays': [(name, weekdays[number]) for number, name in WEEKDAYS], 'weekday_max': max(weekdays) or 1,
        'new_reviews': Review.objects.filter(status=Review.Status.PENDING).count(),
        'new_messages': Message.objects.filter(read=False).count(), 'seats': locale.seats})


def filtered_bookings(request):
    day = parse_day(request.GET.get('giorno'))
    query = request.GET.get('q', '').strip()[:80]
    bookings = Booking.objects.all()
    if query:
        digits = ''.join(char for char in query if char in '0123456789')
        condition = Q(name__icontains=query) | Q(code__iexact=query)
        if len(digits) >= 4:
            condition |= Q(phone__contains=digits)
        bookings = bookings.filter(condition).order_by('-date', '-time')
    else:
        bookings = bookings.filter(date=day)
    status = request.GET.get('stato', '')
    if status in Status.values:
        bookings = bookings.filter(status=status)
    return day, query, status, bookings


def parse_day(text):
    try:
        return parse_date(text or '') or timezone.localdate()
    except ValueError:  # per esempio 2026-02-31
        return timezone.localdate()


def shift(day, days):
    try:
        return day + timedelta(days=days)
    except OverflowError:
        return day


@staff
def bookings(request):
    day, query, status, found = filtered_bookings(request)
    active = [b for b in found if b.is_active]
    page = Paginator(found, 100).get_page(request.GET.get('page'))
    page.object_list = with_no_shows(page.object_list)
    return render(request, 'gestione/bookings.html', {
        'day': day, 'before': shift(day, -1), 'after': shift(day, 1), 'today': timezone.localdate(), 'query': query,
        'status': status, 'statuses': Status.choices, 'page': page, 'covers': sum(b.covers for b in active),
        'closure': services.closure_on(day)})


def csv_safe(value):
    """Excel esegue come formula le celle che iniziano con questi caratteri: un apostrofo lo impedisce."""
    text = str(value)
    return "'" + text if text.lstrip().startswith(('=', '+', '-', '@')) or text.startswith(('\t', '\r')) else text


@staff
def bookings_csv(request):
    day, query, _, found = filtered_bookings(request)
    out = io.StringIO()
    writer = csv.writer(out, delimiter=';')
    writer.writerow(['Data', 'Ora', 'Nome', 'Telefono', 'Email', 'Persone', 'Tavolo', 'Stato', 'Origine', 'Codice', 'Note'])
    for b in found:
        writer.writerow([csv_safe(value) for value in (
            f'{b.date:%d/%m/%Y}', f'{b.time:%H:%M}', b.name, b.phone, b.email, b.covers, b.table, b.get_status_display(),
            b.get_source_display(), b.code, b.notes)])
    response = HttpResponse('\ufeff' + out.getvalue(), content_type='text/csv; charset=utf-8')
    name = 'ricerca' if query else day.isoformat()
    response['Content-Disposition'] = f'attachment; filename="prenotazioni-{name}.csv"'
    return response


@staff
def booking_edit(request, pk=None):
    booking = get_object_or_404(Booking, pk=pk) if pk else Booking(source=Booking.Source.PHONE)
    initial = {} if pk else {'date': parse_day(request.GET.get('giorno')), 'covers': 2}
    form = StaffBookingForm(request.POST or None, instance=booking, initial=initial)
    if request.method == 'POST' and form.is_valid():
        try:
            services.save_from_staff(form.instance, form.cleaned_data['force'])
        except services.BookingError as error:
            form.add_error(None, f'{error} Per salvarla comunque spunta la casella in fondo.')
        else:
            messages.success(request, 'Prenotazione salvata.')
            return redirect(f"{reverse('manage_bookings')}?giorno={form.instance.date.isoformat()}")
    return render(request, 'gestione/form.html', {
        'form': form, 'title': 'Modifica prenotazione' if pk else 'Nuova prenotazione', 'back': reverse('manage_bookings')})


@staff
@require_POST
def booking_status(request, pk):
    status = request.POST.get('status')
    if status not in Status.values:
        return HttpResponseBadRequest('Stato non valido')
    get_object_or_404(Booking, pk=pk)
    try:
        booking = services.change_status(pk, status)
        messages.success(request, f'{booking.name}: {booking.get_status_display().lower()}.')
    except services.BookingError as error:
        messages.error(request, f'{error} Puoi forzarla da «Modifica».')
    return back(request, 'manage_bookings')


# ---------- menù ----------

@staff
def menu(request):
    return render(request, 'gestione/menu.html', {'categories': Category.objects.prefetch_related('dishes')})


def edit_object(request, model, form_class, pk, title, default, initial=None):
    instance = get_object_or_404(model, pk=pk) if pk else None
    form = form_class(request.POST or None, instance=instance, initial=initial)
    if request.method == 'POST' and form.is_valid():
        form.save()
        messages.success(request, 'Salvato.')
        return redirect(default)
    return render(request, 'gestione/form.html', {'form': form, 'title': title, 'back': reverse(default)})


@staff
def category_edit(request, pk=None):
    return edit_object(request, Category, CategoryForm, pk, 'Categoria', 'manage_menu')


@staff
def dish_edit(request, pk=None):
    dish = get_object_or_404(Dish, pk=pk) if pk else None
    old = dish.price if dish else None
    category = request.GET.get('categoria', '')
    form = DishForm(request.POST or None, instance=dish,
                    initial={'category': category} if category.isascii() and category.isdigit() else None)
    if request.method == 'POST' and form.is_valid():
        services.record_price(form.save(), old, request.user)
        messages.success(request, 'Piatto salvato.')
        return redirect('manage_menu')
    return render(request, 'gestione/form.html', {
        'form': form, 'title': dish.name if dish else 'Nuovo piatto', 'back': reverse('manage_menu'),
        'history': dish.price_changes.select_related('user')[:20] if dish else None})


@staff
@require_POST
def dish_toggle(request, pk):
    dish = get_object_or_404(Dish, pk=pk)
    # Lo stato voluto arriva dal pulsante: due clic non si annullano a vicenda
    dish.available = request.POST.get('available') == '1'
    dish.save(update_fields=['available'])
    messages.success(request, f'{dish.name}: {"disponibile" if dish.available else "esaurito, nascosto dal sito"}.')
    return redirect('manage_menu')


DELETABLE = {'piatto': (Dish, 'manage_menu'), 'categoria': (Category, 'manage_menu'),
             'recensione': (Review, 'manage_reviews'), 'messaggio': (Message, 'manage_messages'),
             'chiusura': (Closure, 'manage_hours'), 'prenotazione': (Booking, 'manage_bookings')}


@staff
def delete(request, kind, pk):
    if kind not in DELETABLE:
        raise Http404
    model, target = DELETABLE[kind]
    item = get_object_or_404(model, pk=pk)
    if request.method == 'POST':
        try:
            item.delete()
            messages.success(request, 'Eliminato.')
        except ProtectedError:
            messages.error(request, 'La categoria contiene ancora dei piatti: spostali o eliminali prima.')
        return redirect(target)
    return render(request, 'gestione/delete.html', {'item': item, 'kind': kind, 'back': reverse(target)})


@staff
def prices(request):
    form = PriceForm(request.POST or None)
    rows, fingerprint = None, ''
    if request.method == 'POST' and form.is_valid():
        data = form.cleaned_data
        if 'apply' in request.POST:
            changed = services.apply_prices(data['category'], data['percent'], data['step'],
                                            request.POST.get('fingerprint', ''), request.user)
            if changed is not None:
                messages.success(request, f'Prezzi aggiornati: {changed}.')
                return redirect('manage_menu')
            messages.error(request, 'Nel frattempo i prezzi sono cambiati: ricontrolla l’anteprima.')
        dishes = list(services.dishes_for_prices(data['category']))
        rows = services.price_preview(dishes, data['percent'], data['step'])
        fingerprint = services.price_fingerprint(dishes)
    return render(request, 'gestione/prices.html', {'form': form, 'rows': rows, 'fingerprint': fingerprint})


@staff
def qr(request):
    """Foglio da stampare per i tavoli: il codice apre il menù aggiornato."""
    url = request.build_absolute_uri(reverse('menu'))
    image = segno.make(url, error='m', micro=False)
    return render(request, 'gestione/qr.html', {'url': url, 'image': image.svg_data_uri(scale=8, border=4)})


# ---------- recensioni e messaggi ----------

@staff
def manage_reviews(request):
    status = request.GET.get('stato', '')
    found = Review.objects.all()
    if status in Review.Status.values:
        found = found.filter(status=status)
    return render(request, 'gestione/reviews.html', {
        'page': Paginator(found, 20).get_page(request.GET.get('page')), 'status': status, 'statuses': Review.Status.choices,
        'rating': services.rating_summary()})


@staff
@require_POST
def review_update(request, pk):
    review = get_object_or_404(Review, pk=pk)
    if 'status' in request.POST:
        if request.POST['status'] not in Review.Status.values:
            return HttpResponseBadRequest('Stato non valido')
        review.status = request.POST['status']
        review.save(update_fields=['status'])
        messages.success(request, f'Recensione {review.get_status_display().lower()}.')
    else:
        form = ReplyForm(request.POST, instance=review)
        if form.is_valid():
            form.save()
            messages.success(request, 'Risposta salvata.')
        else:
            messages.error(request, 'Risposta troppo lunga: massimo 1000 caratteri.')
    return back(request, 'manage_reviews')


@staff
def manage_messages(request):
    return render(request, 'gestione/messages.html', {
        'page': Paginator(Message.objects.all(), 30).get_page(request.GET.get('page'))})


@staff
@require_POST
def message_read(request, pk):
    message = get_object_or_404(Message, pk=pk)
    message.read = request.POST.get('read') == '1'
    message.save(update_fields=['read'])
    return back(request, 'manage_messages')


# ---------- impostazioni ----------

@staff
def settings_view(request):
    form = LocaleForm(request.POST or None, instance=Locale.load())
    if request.method == 'POST' and form.is_valid():
        form.save()
        messages.success(request, 'Impostazioni salvate.')
        return redirect('manage_settings')
    return render(request, 'gestione/form.html', {'form': form, 'title': 'Impostazioni', 'back': reverse('dashboard')})


@staff
def hours(request):
    posted = request.POST if request.method == 'POST' else None
    formset = HoursFormSet(posted if posted and 'form-TOTAL_FORMS' in posted else None, queryset=OpeningHours.objects.all())
    closure_form = ClosureForm(posted if posted and 'start' in posted else None)
    if formset.is_bound and formset.is_valid():
        formset.save()
        messages.success(request, 'Orari salvati.')
        return redirect('manage_hours')
    if closure_form.is_bound and closure_form.is_valid():
        closure = closure_form.save()
        affected = Booking.objects.filter(date__range=(closure.start, closure.end),
                                          status__in=(Status.PENDING, Status.CONFIRMED)).count()
        messages.success(request, 'Chiusura aggiunta.')
        if affected:
            messages.error(request, f'Attenzione, prenotazioni già prese in quei giorni: {affected}. Avvisa i clienti.')
        return redirect('manage_hours')
    return render(request, 'gestione/hours.html', {
        'formset': formset, 'closure_form': closure_form,
        'closures': Closure.objects.filter(end__gte=timezone.localdate())})
