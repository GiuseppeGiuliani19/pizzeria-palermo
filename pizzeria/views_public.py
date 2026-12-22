import uuid

from django.contrib import messages
from django.core.paginator import Paginator
from django.db import IntegrityError, transaction
from django.db.models import Prefetch
from django.http import HttpResponse
from django.shortcuts import get_object_or_404, redirect, render
from django.utils import timezone
from django.views.decorators.http import require_GET, require_POST, require_safe

from . import accessi, services, throttle
from .forms import BookingForm, LookupForm, MessageForm, ReviewForm, SlotForm
from .models import ALLERGENS, Booking, Category, Closure, Dish, Locale, Review

TOO_MANY = 'Troppi invii in poco tempo: riprova più tardi oppure chiamaci.'


def visible_menu():
    return Category.objects.filter(visible=True).prefetch_related(
        Prefetch('dishes', Dish.objects.filter(available=True).order_by('position', 'name')))


def upcoming_closures():
    return Closure.objects.filter(end__gte=timezone.localdate())[:5]


@require_safe
def home(request):
    return render(request, 'pizzeria/home.html', {
        'featured': Dish.objects.filter(featured=True, available=True, category__visible=True).select_related('category')[:6],
        'reviews': Review.objects.filter(status=Review.Status.PUBLISHED)[:3],
        'rating': services.rating_summary(), 'closures': upcoming_closures()})


@require_safe
def menu(request):
    return render(request, 'pizzeria/menu.html', {
        'categories': [c for c in visible_menu() if c.dishes.all()], 'allergens': ALLERGENS})


def book(request):
    locale = Locale.load()
    if request.method == 'POST':
        form = BookingForm(request.POST, locale=locale)
        if throttle.blocked(request, 'prenota', 20, 60):
            form.is_valid()
            form.add_error(None, TOO_MANY)
        elif form.is_valid():
            data = {key: form.cleaned_data[key] for key in
                    ('date', 'time', 'covers', 'name', 'phone', 'email', 'notes', 'request_id')}
            try:
                booking = services.book_online(**data)
            except services.BookingError as error:
                form.add_error(None, str(error))
            else:
                throttle.record(request, 'prenota')
                return redirect(booking)
        day, covers = form.cleaned_data.get('date'), form.cleaned_data.get('covers')
    else:
        initial = {'request_id': uuid.uuid4()}
        if 'date' in request.GET:
            query = SlotForm(request.GET, locale=locale)
            if not query.is_valid():
                template = 'pizzeria/_slots.html' if 'solo' in request.GET else 'pizzeria/book.html'
                form = BookingForm(initial=initial, locale=locale)
                return render(request, template, {'form': form, 'query_errors': query.errors})
            day, covers = query.cleaned_data['date'], query.cleaned_data['covers']
        else:
            covers = min(2, locale.max_party)
            day = services.first_bookable_day(locale, covers)
        form = BookingForm(initial={**initial, 'date': day, 'covers': covers}, locale=locale)
    slots = services.slots(day, covers, locale) if day and covers else []
    context = {'form': form, 'slots': slots, 'day': day, 'covers': covers,
               'any_slot': any(slot.available for slot in slots),
               'closure': services.closure_on(day) if day else None,
               'chosen': form.data.get('time', '') if form.is_bound else ''}
    return render(request, 'pizzeria/_slots.html' if 'solo' in request.GET else 'pizzeria/book.html', context)


@require_safe
def booking_detail(request, token):
    return render(request, 'pizzeria/booking_detail.html', {'booking': get_object_or_404(Booking, token=token)})


@require_POST
def booking_cancel(request, token):
    get_object_or_404(Booking, token=token)
    try:
        services.cancel_by_customer(token)
        messages.success(request, 'Prenotazione annullata. Grazie per averci avvisato.')
    except services.BookingError as error:
        messages.error(request, str(error))
    return redirect('booking_detail', token)


@require_GET
def booking_calendar(request, token):
    booking = get_object_or_404(Booking, token=token)
    response = HttpResponse(services.calendar_file(booking, Locale.load()), content_type='text/calendar; charset=utf-8')
    response['Content-Disposition'] = f'attachment; filename="prenotazione-{booking.code}.ics"'
    return response


def booking_lookup(request):
    form = LookupForm(request.POST or None)
    if request.method == 'POST':
        if throttle.blocked(request, 'cerca', accessi.LIMIT, 15):
            if not throttle.blocked(request, 'cerca', accessi.LIMIT + 1, 15):  # sesto tentativo: un solo avviso
                throttle.record(request, 'cerca')
                accessi.alert(accessi.client_ip(request), 'codice di una prenotazione')
            form.is_valid()
            form.add_error(None, TOO_MANY)
        elif form.is_valid():
            booking = Booking.objects.filter(**form.cleaned_data).first()
            if booking:
                return redirect(booking)
            throttle.record(request, 'cerca')
            form.add_error(None, 'Nessuna prenotazione con questo codice e questo telefono.')
    return render(request, 'pizzeria/booking_lookup.html', {'form': form})


def reviews(request):
    form = ReviewForm(request.POST or None)
    if request.method == 'POST':
        if throttle.blocked(request, 'recensione', 8, 60):
            form.is_valid()
            form.add_error(None, TOO_MANY)
        else:
            throttle.record(request, 'recensione')  # anche i codici sbagliati contano
            if form.is_valid():
                review = form.save(commit=False)
                review.booking = getattr(form, 'booking', None)
                review.verified = review.booking is not None
                try:
                    with transaction.atomic():
                        review.save()
                except IntegrityError:
                    form.add_error('code', 'Per questa visita c’è già una recensione.')
                else:
                    messages.success(request, 'Grazie! La recensione sarà pubblicata dopo la lettura del nostro staff.')
                    return redirect('reviews')
    published = Review.objects.filter(status=Review.Status.PUBLISHED)
    return render(request, 'pizzeria/reviews.html', {
        'form': form, 'rating': services.rating_summary(), 'page': Paginator(published, 10).get_page(request.GET.get('page'))})


def contacts(request):
    form = MessageForm(request.POST or None)
    if request.method == 'POST':
        if throttle.blocked(request, 'messaggio', 5, 60):
            form.is_valid()
            form.add_error(None, TOO_MANY)
        elif form.is_valid():
            form.save()
            throttle.record(request, 'messaggio')
            messages.success(request, 'Messaggio inviato: ti rispondiamo appena possibile.')
            return redirect('contacts')
    return render(request, 'pizzeria/contacts.html', {'form': form, 'closures': upcoming_closures()})


@require_safe
def privacy(request):
    return render(request, 'pizzeria/privacy.html')


@require_safe
def robots(request):
    return HttpResponse('User-agent: *\nDisallow: /prenotazione/\n',
                        content_type='text/plain')
