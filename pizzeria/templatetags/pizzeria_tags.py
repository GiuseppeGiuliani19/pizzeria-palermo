import json
from urllib.parse import quote

from django import template
from django.utils import formats
from django.utils.safestring import mark_safe

register = template.Library()


@register.filter
def euro(value):
    return f'{formats.number_format(value, 2)} €' if value is not None else ''


@register.filter
def stars(value):
    full = max(0, min(5, round(value or 0)))
    return '★' * full + '☆' * (5 - full)


@register.filter
def phone(value):
    """+393331234567 → 333 123 4567; i numeri esteri restano come sono."""
    text = str(value or '')
    if text.startswith('+39') and len(text) == 13:
        return f'{text[3:6]} {text[6:9]} {text[9:]}'
    return text


@register.simple_tag
def whatsapp(booking, locale):
    day = formats.date_format(booking.date, 'l j F').lower()
    status = {'attesa': 'abbiamo ricevuto la tua richiesta di prenotazione',
              'confermata': 'la tua prenotazione è confermata',
              'annullata': 'la tua prenotazione è stata annullata'}.get(booking.status, 'ti scriviamo per la tua prenotazione')
    text = (f'Ciao {booking.name}, {status}: {day} alle {booking.time:%H:%M}, persone: {booking.covers}. '
            f'Codice {booking.code}. {locale.name}')
    return f'https://wa.me/{booking.phone.lstrip("+")}?text={quote(text)}'


@register.simple_tag
def structured_data(locale, week, menu_url, page_url):
    """Dati per i motori di ricerca (schema.org)."""
    english = ['Monday', 'Tuesday', 'Wednesday', 'Thursday', 'Friday', 'Saturday', 'Sunday']
    data = {
        '@context': 'https://schema.org', '@type': 'Restaurant', 'name': locale.name, 'url': page_url,
        'servesCuisine': ['Pizza', 'Siciliana'], 'hasMenu': menu_url, 'telephone': locale.phone_link,
        'acceptsReservations': locale.booking_enabled,
        'address': {'@type': 'PostalAddress', 'streetAddress': locale.address, 'addressLocality': locale.city,
                    'addressCountry': 'IT'},
        'openingHoursSpecification': [
            {'@type': 'OpeningHoursSpecification', 'dayOfWeek': english[hours.weekday],
             'opens': f'{hours.opens:%H:%M}', 'closes': f'{hours.closes:%H:%M}'}
            for _, day in week for hours in day],
    }
    text = json.dumps(data, ensure_ascii=False)
    for char, code in (('<', '\\u003C'), ('>', '\\u003E'), ('&', '\\u0026')):
        text = text.replace(char, code)
    return mark_safe(f'<script type="application/ld+json">{text}</script>')
