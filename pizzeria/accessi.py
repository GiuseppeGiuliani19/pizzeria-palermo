"""Accessi falliti: dopo 5 errori l'indirizzo si ferma per 15 minuti, dal sesto tentativo parte un avviso.

L'avviso arriva al titolare dell'account (al prossimo accesso e per email) e a chi gestisce il sito.
Si blocca l'indirizzo e non l'account: altrimenti chiunque potrebbe chiudere fuori il vero proprietario.
"""
import logging
from datetime import timedelta

from django.conf import settings
from django.contrib import messages
from django.contrib.auth import get_user_model
from django.contrib.auth.forms import AuthenticationForm
from django.contrib.auth.signals import user_logged_in, user_login_failed
from django.core.exceptions import PermissionDenied, ValidationError
from django.core.mail import send_mail
from django.dispatch import receiver
from django.utils import timezone

from .models import AccessAlert, FailedLogin

logger = logging.getLogger('accessi')
LIMIT, WINDOW = 5, timedelta(minutes=15)
KEEP = timedelta(days=30)
MAX_ROWS = 50  # oltre non si scrive più nulla: chi insiste non deve riempire il database
TOO_MANY = 'Troppi tentativi: riprova tra 15 minuti.'


def client_ip(request):
    if settings.BEHIND_PROXY:
        # L'ultimo valore lo aggiunge il proxy; i precedenti li può inventare il visitatore
        forwarded = request.META.get('HTTP_X_FORWARDED_FOR', '').split(',')[-1].strip()
        if forwarded:
            return forwarded[:45]
    return request.META.get('REMOTE_ADDR', '')


def recent(**who):
    return FailedLogin.objects.filter(created_at__gte=timezone.now() - WINDOW, **who).count()


def login_blocked(request):
    return recent(ip=client_ip(request)) >= LIMIT


def note_failure(request, username):
    ip, username = client_ip(request), str(username or '').replace('\0', '')[:150]
    if recent(ip=ip) >= MAX_ROWS:
        return
    now = timezone.now()
    old = now - KEEP
    FailedLogin.objects.filter(created_at__lt=old).delete()
    AccessAlert.objects.filter(created_at__lt=old).delete()
    FailedLogin.objects.create(ip=ip, username=username, created_at=now)
    # Anche tanti indirizzi diversi contro lo stesso account fanno scattare l'avviso
    if to_report(ip=ip) or (username and to_report(username=username)):
        alert(ip, username)


def to_report(**who):
    known = AccessAlert.objects.filter(created_at__gte=timezone.now() - WINDOW, **who)
    return recent(**who) > LIMIT and not known.exists()


def alert(ip, username):
    AccessAlert.objects.create(ip=ip, username=username, created_at=timezone.now())
    logger.warning('Più di %s accessi falliti: indirizzo %s, utente %r', LIMIT, ip, username)
    if not settings.EMAIL_HOST:
        return
    owner = get_user_model().objects.filter(username=username, is_active=True).first()
    text = (f'Più di {LIMIT} tentativi di accesso falliti con il nome utente "{username}" '
            f'dall\'indirizzo {ip}.\nSe non eri tu, cambia la password.')
    for address in {settings.ALERT_EMAIL, owner.email if owner else ''} - {''}:
        try:
            send_mail('Tentativi di accesso sospetti', text, None, [address])
        except Exception:  # la posta non deve mai bloccare il sito
            logger.exception('Avviso non inviato')


class ThrottledLogin:
    """Primo backend: ferma ogni accesso dall'indirizzo bloccato, anche dall'amministrazione. Non carica utenti."""

    def authenticate(self, request, **credentials):
        if request is not None and login_blocked(request):
            raise PermissionDenied


@receiver(user_login_failed)
def count_failure(sender, credentials=None, request=None, **kwargs):
    if request is not None:
        note_failure(request, (credentials or {}).get('username'))


@receiver(user_logged_in)
def tell_owner(sender, request, user, **kwargs):
    if not hasattr(request, '_messages'):
        return
    mine = AccessAlert.objects.filter(username=user.get_username(), seen=False)
    last = mine.order_by('-created_at').first()
    if last:
        when = timezone.localtime(last.created_at).strftime('%d/%m/%Y alle %H:%M')
        messages.warning(request, f'Attenzione: più di {LIMIT} tentativi di accesso falliti al tuo account '
                                  f'(ultimo avviso il {when}, indirizzo {last.ip}). Se non eri tu, cambia la password.')
        mine.update(seen=True)
    if user.is_staff:
        week = AccessAlert.objects.filter(created_at__gte=timezone.now() - timedelta(days=7)).count()
        if week:
            messages.warning(request, f'Avvisi di sicurezza negli ultimi 7 giorni: {week}. '
                                      'Li trovi in fondo alla pagina «Oggi».')


class LoginForm(AuthenticationForm):
    def clean(self):
        if self.request is not None and login_blocked(self.request):
            note_failure(self.request, self.cleaned_data.get('username'))
            raise ValidationError(TOO_MANY)
        return super().clean()
