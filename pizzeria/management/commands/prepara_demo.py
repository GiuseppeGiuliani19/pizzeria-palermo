import os
import re

from django.conf import settings
from django.contrib.auth import get_user_model
from django.contrib.auth.password_validation import validate_password
from django.core.exceptions import ValidationError
from django.core.management import call_command
from django.core.management.base import BaseCommand, CommandError

from pizzeria.models import Category

USERNAME = 'staff'
TAKEN = {'gestione', 'admin', 'menu', 'prenota', 'prenotazione', 'recensioni', 'contatti', 'privacy', 'static', 'accesso'}


def path_problems(path):
    if path.lower() in TAKEN:
        return ['GESTIONE_PATH: questa parola è troppo facile da indovinare o già usata dal sito, scegline un\'altra']
    found = []
    if len(path) < 8:
        found.append(f'GESTIONE_PATH: servono almeno 8 caratteri, ora sono {len(path)}')
    if len(path) > 60:
        found.append('GESTIONE_PATH: massimo 60 caratteri')
    if re.search(r'[^A-Za-z0-9_-]', path):
        found.append('GESTIONE_PATH: solo lettere senza accento, numeri e trattini; niente spazi, punti o barre')
    return found


def password_problems(password, user):
    found = []
    if password != password.strip():
        found.append('STAFF_PASSWORD: c\'è uno spazio all\'inizio o alla fine')
    try:
        validate_password(password, user)
    except ValidationError as error:
        reasons = {'password_too_short': f'servono almeno 8 caratteri, ora sono {len(password)}',
                   'password_too_common': 'è una password troppo comune', 'password_entirely_numeric': 'non può avere solo numeri',
                   'password_too_similar': 'è troppo simile al nome utente'}
        found += ['STAFF_PASSWORD: ' + reasons.get(e.code, 'non va bene') for e in error.error_list]
    return found


class Command(BaseCommand):
    help = 'Prepara la demo online: tabelle, dati di esempio e utente «staff» con la password di STAFF_PASSWORD.'

    def add_arguments(self, parser):
        parser.add_argument('--solo-controlli', action='store_true', help='controlla le variabili e crea solo le tabelle')

    def handle(self, *args, solo_controlli=False, **options):
        if not settings.DEMO:
            raise CommandError('Questo comando serve solo alla demo: imposta DEMO=1.')
        User, password = get_user_model(), os.environ.get('STAFF_PASSWORD', '')
        # Tutti i problemi insieme, senza mai scrivere i valori nei log
        problems = path_problems(settings.STAFF_PATH) + password_problems(password, User(username=USERNAME))
        if problems:
            raise CommandError('VALORI DA CORREGGERE (su Render: Environment)\n' + '\n'.join(f'  - {p}' for p in problems))
        call_command('migrate', verbosity=0, interactive=False)
        if solo_controlli:
            return
        if not Category.objects.exists():
            call_command('dati_iniziali', esempi=True, verbosity=0, stdout=self.stdout)
        user, _ = User.objects.get_or_create(username=USERNAME, defaults={'is_staff': True})
        if not user.check_password(password):
            user.set_password(password)
            user.save()
        self.stdout.write(self.style.SUCCESS(f'Demo pronta. Utente del gestionale: {USERNAME}'))
