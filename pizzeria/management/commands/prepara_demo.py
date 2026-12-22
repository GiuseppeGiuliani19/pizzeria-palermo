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


class Command(BaseCommand):
    help = 'Prepara la demo online: tabelle, dati di esempio e utente «staff» con la password di STAFF_PASSWORD.'

    def add_arguments(self, parser):
        parser.add_argument('--solo-controlli', action='store_true', help='controlla le variabili e crea solo le tabelle')

    def handle(self, *args, solo_controlli=False, **options):
        if not settings.DEMO:
            raise CommandError('Questo comando serve solo alla demo: imposta DEMO=1.')
        path, password = settings.STAFF_PATH, os.environ.get('STAFF_PASSWORD', '')
        if not re.fullmatch(r'[A-Za-z0-9_-]{8,60}', path) or path.lower() in TAKEN:
            raise CommandError('GESTIONE_PATH: scegli almeno 8 tra lettere senza accento, numeri e trattini, per esempio '
                               'una parola inventata con dei numeri.')
        User = get_user_model()
        try:
            validate_password(password, User(username=USERNAME))
        except ValidationError:
            raise CommandError('STAFF_PASSWORD non va bene: servono almeno 8 caratteri, non solo numeri, e niente password comuni.')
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
