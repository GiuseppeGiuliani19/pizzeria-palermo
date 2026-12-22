from datetime import timedelta

from django.conf import settings
from django.contrib.auth.signals import user_login_failed
from django.core.exceptions import PermissionDenied
from django.dispatch import receiver
from django.utils import timezone
from django.utils.crypto import salted_hmac

from .models import Attempt


def client_ip(request):
    if settings.BEHIND_PROXY:
        # L'ultimo valore lo aggiunge il proxy; i precedenti li può inventare il visitatore
        forwarded = request.META.get('HTTP_X_FORWARDED_FOR', '').split(',')[-1].strip()
        if forwarded:
            return forwarded
    return request.META.get('REMOTE_ADDR', '')


def _key(request, action):
    return salted_hmac('pizzeria.throttle', f'{action}:{client_ip(request)}', algorithm='sha256').hexdigest()


def blocked(request, action, limit, minutes):
    since = timezone.now() - timedelta(minutes=minutes)
    return Attempt.objects.filter(key=_key(request, action), created_at__gte=since).count() >= limit


def record(request, action):
    now = timezone.now()
    Attempt.objects.filter(created_at__lt=now - timedelta(days=1)).delete()
    Attempt.objects.create(key=_key(request, action), created_at=now)


LOGIN = {'action': 'accesso', 'limit': 10, 'minutes': 15}


class ThrottledLogin:
    """Primo backend: dopo troppi errori ferma ogni accesso, anche da /admin/. Non carica utenti."""

    def authenticate(self, request, **credentials):
        if request is not None and blocked(request, **LOGIN):
            raise PermissionDenied


@receiver(user_login_failed)
def count_failure(sender, request=None, **kwargs):
    if request is not None and not blocked(request, **LOGIN):
        record(request, LOGIN['action'])
