"""Regole del locale: orari, posti liberi, prenotazioni, prezzi."""
import logging
from dataclasses import dataclass
from datetime import datetime, time, timedelta, timezone as utc_timezone
from decimal import ROUND_HALF_UP, Decimal

from django.conf import settings
from django.core.mail import send_mail
from django.db import transaction
from django.db.models import Avg, Count
from django.utils import formats, timezone

from .models import Booking, Closure, Dish, Locale, OpeningHours, PriceChange, Review

logger = logging.getLogger(__name__)
MAX_ACTIVE_PER_PHONE = 3


class BookingError(Exception):
    """Prenotazione non possibile: il messaggio è pensato per chi sta prenotando."""


# ---------- orari ----------

def closure_on(day):
    return Closure.objects.filter(start__lte=day, end__gte=day).first()


def hours_on(day):
    return [] if closure_on(day) else list(OpeningHours.objects.filter(weekday=day.weekday()))


def _at(day, minutes):
    return timezone.make_aware(datetime.combine(day + timedelta(days=minutes // 1440),
                                                time(minutes % 1440 // 60, minutes % 60)))


def opening_status(now=None):
    """(aperto, istante): l'orario di chiusura se è aperto, la prossima apertura se è chiuso, altrimenti None."""
    now = timezone.localtime(now)
    today = now.date()
    for day in (today - timedelta(days=1), today):  # ieri: chi chiude dopo mezzanotte
        for hours in hours_on(day):
            if _at(day, hours.start) <= now < _at(day, hours.end):
                return True, _at(day, hours.end)
    for offset in range(60):
        day = today + timedelta(days=offset)
        for hours in hours_on(day):
            if _at(day, hours.start) > now:
                return False, _at(day, hours.start)
    return False, None


# ---------- posti ----------

@dataclass
class Slot:
    time: time
    free: int
    available: bool


def _day_bookings(day, exclude=None):
    bookings = Booking.objects.filter(date=day, status__in=Booking.ACTIVE)
    return list(bookings.exclude(pk=exclude) if exclude else bookings)


def peak_covers(bookings, start, stay):
    """Massimo di persone sedute insieme tra start e start + stay."""
    moments = {start} | {b.start for b in bookings if start < b.start < start + stay}
    return max(sum(b.covers for b in bookings if b.start <= moment < b.start + stay) for moment in moments)


def slots(day, covers, locale=None, now=None):
    """Orari prenotabili online in un giorno. Si prenota solo fino a mezzanotte."""
    locale = locale or Locale.load()
    now = timezone.localtime(now)
    if not locale.booking_enabled or not now.date() <= day <= now.date() + timedelta(days=locale.days_ahead):
        return []
    bookings = _day_bookings(day)
    earliest = now + timedelta(minutes=locale.notice_minutes)
    result = {}
    for hours in hours_on(day):
        last = min(hours.end - locale.last_seating_minutes, 1439)
        for start in range(hours.start, last + 1, locale.slot_minutes):
            free = max(locale.seats - peak_covers(bookings, start, locale.stay_minutes), 0)
            fits = covers <= min(free, locale.max_party) and _at(day, start) >= earliest
            result[start] = Slot(time(start // 60, start % 60), free, fits)
    return [result[start] for start in sorted(result)]


def first_bookable_day(locale, covers=2):
    today = timezone.localdate()
    for offset in range(min(locale.days_ahead, 30) + 1):
        day = today + timedelta(days=offset)
        if any(slot.available for slot in slots(day, covers, locale)):
            return day
    return today


# ---------- prenotazioni ----------

def _lock():
    """Da chiamare in una transazione: tiene in fila chi prenota, anche su PostgreSQL o MySQL."""
    Locale.load()
    return Locale.objects.select_for_update().get(pk=1)


def _same_request(data):
    booking = Booking.objects.filter(request_id=data['request_id']).first() if data.get('request_id') else None
    if booking and all(getattr(booking, field) == data[field] for field in ('date', 'time', 'covers', 'phone')):
        return booking
    if booking:  # tornato indietro nel browser e cambiato i dati: è una richiesta nuova
        data.pop('request_id')
    return None


@transaction.atomic
def book_online(**data):
    """Prenota dal sito. Lo stesso invio ripetuto (doppio clic) restituisce la stessa prenotazione."""
    locale = _lock()
    data = {key: value for key, value in data.items() if value is not None}
    repeated = _same_request(data)
    if repeated:
        return repeated
    if not locale.booking_enabled:
        raise BookingError('Le prenotazioni online sono sospese: chiamaci al telefono.')
    if data['covers'] > locale.max_party:
        raise BookingError(f'Online si prenota fino a {locale.max_party} persone: per gruppi più grandi chiamaci.')
    slot = next((s for s in slots(data['date'], data['covers'], locale) if s.time == data['time']), None)
    if slot is None:
        raise BookingError('Questo orario non è prenotabile: scegline uno dall’elenco.')
    if not slot.available:
        raise BookingError('Questo orario non è più disponibile: scegline un altro.')
    mine = Booking.objects.filter(phone=data['phone'], date__gte=timezone.localdate(),
                                  status__in=(Booking.Status.PENDING, Booking.Status.CONFIRMED))
    if mine.filter(date=data['date'], time=data['time']).exists():
        raise BookingError('Con questo numero c’è già una prenotazione per lo stesso orario.')
    if mine.count() >= MAX_ACTIVE_PER_PHONE:
        raise BookingError(f'Con questo numero ci sono già {MAX_ACTIVE_PER_PHONE} prenotazioni: per aggiungerne altre chiamaci.')
    status = Booking.Status.CONFIRMED if locale.auto_confirm else Booking.Status.PENDING
    booking = Booking.objects.create(source=Booking.Source.WEB, status=status, **data)
    transaction.on_commit(lambda: send_status_email(booking))
    return booking


def _check_room(booking, locale):
    if not any(h.start <= booking.start < h.end for h in hours_on(booking.date)):
        raise BookingError('In quel momento il locale è chiuso.')
    peak = peak_covers(_day_bookings(booking.date, booking.pk), booking.start, locale.stay_minutes)
    if peak + booking.covers > locale.seats:
        raise BookingError(f'Posti insufficienti: ne restano {max(locale.seats - peak, 0)}.')


@transaction.atomic
def save_from_staff(booking, force=False):
    """Salva una prenotazione dal gestionale; con force si possono superare orari e posti."""
    locale = _lock()
    if booking.is_active and not force:
        _check_room(booking, locale)
    booking.save()
    return booking


@transaction.atomic
def change_status(pk, status):
    locale = _lock()
    booking = Booking.objects.select_for_update().get(pk=pk)
    was_active, old = booking.is_active, booking.status
    if status == old:
        return booking
    booking.status = status
    if booking.is_active and not was_active:  # il posto liberato potrebbe averlo preso un altro
        _check_room(booking, locale)
    booking.save(update_fields=['status'])
    if status in (Booking.Status.CONFIRMED, Booking.Status.CANCELLED) and booking.starts_at > timezone.now():
        transaction.on_commit(lambda: send_status_email(booking))
    return booking


@transaction.atomic
def cancel_by_customer(token):
    _lock()
    booking = Booking.objects.select_for_update().get(token=token)
    if not booking.can_be_cancelled:
        raise BookingError('Questa prenotazione non si può più annullare online: chiamaci.')
    booking.status = Booking.Status.CANCELLED
    booking.save(update_fields=['status'])
    return booking


def send_status_email(booking):
    """Le email sono un di più: se il server di posta non risponde la prenotazione resta valida."""
    if not booking.email or not settings.EMAIL_HOST:
        return
    locale = Locale.load()
    text = (f'Ciao {booking.name},\n\nla tua prenotazione è: {booking.get_status_display().lower()}.\n'
            f'{formats.date_format(booking.date, "l j F Y").lower()}, ore {booking.time:%H:%M}, persone: {booking.covers}\n'
            f'Codice: {booking.code}\n\n{locale.name}\n{locale.address}, {locale.city}\n{locale.phone}\n')
    try:
        send_mail(f'Prenotazione {booking.code}', text, None, [booking.email])
    except Exception:
        logger.exception('Email non inviata per la prenotazione %s', booking.pk)


def calendar_file(booking, locale):
    def escape(text):
        return text.replace('\\', '\\\\').replace(';', '\\;').replace(',', '\\,').replace('\r', '').replace('\n', '\\n')

    def fold(line):  # al massimo 75 byte per riga (RFC 5545)
        parts, current = [], ''
        for char in line:
            if len((current + char).encode()) > 74:
                parts.append(current)
                current = ''
            current += char
        return '\r\n '.join(parts + [current])

    stamp = '%Y%m%dT%H%M%SZ'
    start = booking.starts_at.astimezone(utc_timezone.utc)
    cancelled = booking.status == Booking.Status.CANCELLED
    lines = [
        'BEGIN:VCALENDAR', 'VERSION:2.0', 'PRODID:-//Pizzeria//Prenotazioni//IT', 'BEGIN:VEVENT',
        f'UID:{booking.request_id}@pizzeria', f'DTSTAMP:{timezone.now().astimezone(utc_timezone.utc):{stamp}}',
        f'DTSTART:{start:{stamp}}', f'DTEND:{start + timedelta(minutes=locale.stay_minutes):{stamp}}',
        f'STATUS:{"CANCELLED" if cancelled else "CONFIRMED" if booking.status != Booking.Status.PENDING else "TENTATIVE"}',
        f'SUMMARY:{escape(f"{locale.name}, tavolo per {booking.covers}")}',
        f'LOCATION:{escape(f"{locale.address}, {locale.city}")}',
        f'DESCRIPTION:{escape(f"Codice {booking.code}. Telefono {locale.phone}")}',
        'END:VEVENT', 'END:VCALENDAR',
    ]
    return '\r\n'.join(fold(line) for line in lines) + '\r\n'


def anonymize_old_data(today=None):
    """Toglie nome e contatti dalle prenotazioni più vecchie del periodo scelto; restano i numeri."""
    from .models import Message
    limit = (today or timezone.localdate()) - timedelta(days=30 * Locale.load().retention_months)
    old = Booking.objects.filter(date__lt=limit).exclude(name='Dati rimossi')
    bookings = old.update(name='Dati rimossi', phone='', email='', notes='')
    messages, _ = Message.objects.filter(created_at__date__lt=limit).delete()
    return bookings, messages


# ---------- prezzi ----------

@transaction.atomic
def record_price(dish, old, user):
    if old is not None and old != dish.price:
        PriceChange.objects.create(dish=dish, old=old, new=dish.price, user=user)


def price_preview(dishes, percent, step):
    """Nuovi prezzi con una variazione percentuale, arrotondati al multiplo di step più vicino."""
    rows = []
    for dish in dishes:
        raw = dish.price * (100 + Decimal(percent)) / 100
        new = (raw / step).quantize(Decimal(1), rounding=ROUND_HALF_UP) * step
        rows.append((dish, min(max(new, step), Decimal('999.99')).quantize(Decimal('0.01'))))
    return rows


def price_fingerprint(dishes):
    return ','.join(f'{dish.pk}:{dish.price}' for dish in sorted(dishes, key=lambda dish: dish.pk))


@transaction.atomic
def apply_prices(category, percent, step, fingerprint, user):
    """Applica l'anteprima solo se i prezzi sono ancora quelli mostrati: un doppio clic non aumenta due volte."""
    _lock()
    dishes = list(dishes_for_prices(category))
    if price_fingerprint(dishes) != fingerprint:
        return None
    changed = 0
    for dish, new in price_preview(dishes, percent, step):
        if new != dish.price:
            old, dish.price = dish.price, new
            dish.save(update_fields=['price'])
            record_price(dish, old, user)
            changed += 1
    return changed


def dishes_for_prices(category=None):
    dishes = Dish.objects.select_related('category')
    return dishes.filter(category=category) if category else dishes


# ---------- recensioni e numeri ----------

def rating_summary():
    published = Review.objects.filter(status=Review.Status.PUBLISHED)
    total = published.aggregate(average=Avg('rating'), count=Count('pk'))
    by_rating = dict(published.order_by().values_list('rating').annotate(n=Count('pk')))
    return {**total, 'rows': [(stars, by_rating.get(stars, 0)) for stars in range(5, 0, -1)]}
