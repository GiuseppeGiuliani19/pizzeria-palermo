from django.conf import settings

from .models import Locale, WEEKDAYS, OpeningHours
from .services import opening_status


def week_hours():
    by_day = {}
    for hours in OpeningHours.objects.all():
        by_day.setdefault(hours.weekday, []).append(hours)
    return [(name, by_day.get(number, [])) for number, name in WEEKDAYS]


def site(request):
    if request.path.startswith('/admin/'):
        return {}
    is_open, moment = opening_status()
    return {'demo': settings.DEMO, 'locale': Locale.load(), 'is_open': is_open, 'opening_moment': moment, 'week_hours': week_hours}
