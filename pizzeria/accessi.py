"""Accessi falliti: dopo 5 errori l'indirizzo si ferma per 15 minuti, dal sesto tentativo parte un avviso.

L'avviso arriva al titolare dell'account (al prossimo accesso e per email) e a chi gestisce il sito.
Si blocca l'indirizzo e non l'account: altrimenti chiunque potrebbe chiudere fuori il vero proprietario.
"""
import logging
from datetime import timedelta
from ipaddress import ip_address, ip_network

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
    """Una sola connessione IPv6 ha miliardi di indirizzi: si conta la sua rete (/64), non il singolo indirizzo."""
    ip = _address(request)
    try:
        address = ip_address(ip)
        if address.version == 6:
            return str(address.ipv4_mapped or ip_network(f'{address}/64', strict=False))
    except ValueError:
        pass
    return ip


def _address(request):
    direct = request.META.get(settings.CLIENT_IP_HEADER, '').strip() if settings.CLIENT_IP_HEADER != 'HTTP_' else ''
    if direct:
        return direct[:45]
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


def note_attempt(request, username):
    ip, username = client_ip(request), str(username or '').replace('\0', '')[:150]
    if recent(ip=ip) >= MAX_ROWS:
        return None
    now = timezone.now()
    old = now - KEEP
    FailedLogin.objects.filter(created_at__lt=old).delete()
    AccessAlert.objects.filter(created_at__lt=old).delete()
    return FailedLogin.objects.create(ip=ip, username=username, created_at=now)


def report(request, username):
    """Avvisa al sesto errore: dallo stesso indirizzo, o da indirizzi diversi contro lo stesso account."""
    ip, username = client_ip(request), str(username or '').replace('\0', '')[:150]
    if to_report(ip=ip) or (username and to_report(username=username)):
        alert(ip, username)


def to_report(**who):
    known = AccessAlert.objects.filter(created_at__gte=timezone.now() - WINDOW, **who)
    return recent(**who) > LIMIT and not known.exists()


def alert(ip, username):
    now = timezone.now()
    new = AccessAlert.objects.create(ip=ip, username=username, created_at=now)
    if AccessAlert.objects.filter(ip=ip, username=username, created_at__gte=now - WINDOW, pk__lt=new.pk).exists():
        new.delete()  # molte richieste nello stesso istante: basta il primo avviso
        return
    # Il nome digitato non va nel log: per errore potrebbe essere una password
    logger.warning('Più di %s accessi falliti: indirizzo %s', LIMIT, ip)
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
        if request is None:
            return
        # Si conta prima di controllare la password: cento richieste nello stesso istante non passano tutte
        request.login_attempt = note_attempt(request, credentials.get('username'))
        request.login_stopped = recent(ip=client_ip(request)) > LIMIT
        if request.login_stopped:
            raise PermissionDenied


@receiver(user_login_failed)
def count_failure(sender, credentials=None, request=None, **kwargs):
    if request is not None:
        report(request, (credentials or {}).get('username'))


@receiver(user_logged_in)
def tell_owner(sender, request, user, **kwargs):
    if getattr(request, 'login_attempt', None):
        request.login_attempt.delete()  # la password era giusta: non è un errore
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
            note_attempt(self.request, self.cleaned_data.get('username'))
            report(self.request, self.cleaned_data.get('username'))
            raise ValidationError(TOO_MANY)
        return super().clean()

    def get_invalid_login_error(self):
        if getattr(self.request, 'login_stopped', False):
            return ValidationError(TOO_MANY)
        return super().get_invalid_login_error()
