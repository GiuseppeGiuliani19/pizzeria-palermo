from django.core.management.base import BaseCommand

from pizzeria.services import anonymize_old_data


class Command(BaseCommand):
    help = 'Toglie i dati personali più vecchi del periodo scelto nelle impostazioni. Da eseguire una volta al giorno.'

    def handle(self, *args, **options):
        bookings, messages = anonymize_old_data()
        self.stdout.write(f'Prenotazioni rese anonime: {bookings}. Messaggi eliminati: {messages}.')
