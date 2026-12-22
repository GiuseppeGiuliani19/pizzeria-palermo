from datetime import timedelta

from django.utils import timezone
from django.utils.crypto import salted_hmac

from .accessi import client_ip
from .models import Attempt


def _key(request, action):
    return salted_hmac('pizzeria.throttle', f'{action}:{client_ip(request)}', algorithm='sha256').hexdigest()


def blocked(request, action, limit, minutes):
    since = timezone.now() - timedelta(minutes=minutes)
    return Attempt.objects.filter(key=_key(request, action), created_at__gte=since).count() >= limit


def record(request, action):
    now = timezone.now()
    Attempt.objects.filter(created_at__lt=now - timedelta(days=1)).delete()
    Attempt.objects.create(key=_key(request, action), created_at=now)
