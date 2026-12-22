from datetime import time, timedelta
from decimal import Decimal

from django.core.management.base import BaseCommand, CommandError
from django.db import transaction
from django.utils import timezone

from pizzeria.models import Booking, Category, Dish, Locale, OpeningHours, Review
from pizzeria.services import hours_on

# (nome, ingredienti, prezzo, allergeni, opzioni): v vegetariano, p piccante, h in home, s surgelato
MENU = {
    ('Antipasti e fritti', 'Il cibo di strada palermitano'): [
        ('Arancina al burro', 'Riso, prosciutto cotto, mozzarella, besciamella', '3.00', [1, 7], ''),
        ('Arancina alla carne', 'Riso, ragù di carne, piselli', '3.00', [1, 9], ''),
        ('Panelle', 'Frittelle di farina di ceci, prezzemolo, limone', '4.50', [], 'v'),
        ('Cazzilli', 'Crocchè di patate con prezzemolo e menta', '4.50', [], 'v'),
        ('Caponata', 'Melanzane, sedano, olive, capperi, agrodolce', '6.00', [9, 12], 'v'),
    ],
    ('Pizze palermitane', 'Impasti alti e ricette di casa'): [
        ('Sfincione', 'Pomodoro, cipolla, acciughe, caciocavallo, mollica, origano', '8.00', [1, 4, 7], 'h'),
        ('Sfincione bianco bagherese', 'Tuma, ricotta, cipolla, acciughe, mollica', '9.00', [1, 4, 7], ''),
        ('Rianata', 'Pomodoro, acciughe, pecorino, molto origano, aglio', '8.50', [1, 4, 7], 'h'),
        ('Faccia di vecchia', 'Cipolla, pomodoro, caciocavallo, pangrattato', '8.00', [1, 7], 'v'),
    ],
    ('Pizze classiche', ''): [
        ('Marinara', 'Pomodoro, aglio, origano, olio extravergine', '5.50', [1], 'v'),
        ('Margherita', 'Pomodoro, mozzarella, basilico', '6.50', [1, 7], 'v'),
        ('Norma', 'Pomodoro, mozzarella, melanzane fritte, ricotta salata, basilico', '8.50', [1, 7], 'vh'),
        ('Romana', 'Pomodoro, mozzarella, acciughe, origano', '7.50', [1, 4, 7], ''),
        ('Diavola', 'Pomodoro, mozzarella, salame piccante', '8.00', [1, 7], 'p'),
        ('Pistacchio e mortadella', 'Mozzarella, mortadella, crema e granella di pistacchio', '11.00', [1, 7, 8], ''),
    ],
    ('Dolci', ''): [
        ('Cannolo', 'Cialda fritta, ricotta di pecora, cioccolato', '3.50', [1, 6, 7], 'v'),
        ('Cassatina', 'Ricotta, pan di Spagna, pasta di mandorla', '4.00', [1, 3, 7, 8], 'v'),
        ('Gelo di mellone', 'Anguria, amido, gelsomino, pistacchio', '4.00', [8], 'v'),
    ],
    ('Bevande', ''): [
        ('Acqua 75 cl', 'Naturale o frizzante', '2.00', [], ''),
        ('Birra alla spina 40 cl', '', '5.00', [1], ''),
        ('Calice di vino siciliano', 'Bianco o rosso', '4.50', [12], ''),
        ('Gassosa al limone 33 cl', '', '2.50', [], ''),
    ],
}


class Command(BaseCommand):
    help = 'Crea menù, orari e testi di partenza in un database vuoto.'

    def add_arguments(self, parser):
        parser.add_argument('--esempi', action='store_true',
                            help='aggiunge anche prenotazioni e recensioni finte, segnate come esempio')

    @transaction.atomic
    def handle(self, *args, esempi=False, **options):
        if Category.objects.exists() or OpeningHours.objects.exists() or Booking.objects.exists():
            raise CommandError('Il database contiene già dei dati: non tocco nulla.')
        Locale(name='Lievito e Zagara', tagline='Sfincione, rianata e pizza cotta a legna, nel cuore di Palermo.',
               story='Testo di esempio, da riscrivere in Gestione → Impostazioni.\n\nRaccontate qui chi siete, da quando '
                     'impastate e da dove arrivano gli ingredienti.',
               address='Via di Esempio 1', city='90133 Palermo', phone='091 000 0000', email='info@example.com',
               cover_charge=Decimal('1.50')).save()
        for weekday in (0, 2, 3, 4, 5, 6):  # martedì riposo
            OpeningHours.objects.create(weekday=weekday, opens=time(19), closes=time(0) if weekday in (4, 5) else time(23, 30))
        for weekday in (5, 6):
            OpeningHours.objects.create(weekday=weekday, opens=time(12, 30), closes=time(15))
        for position, ((name, description), dishes) in enumerate(MENU.items(), 1):
            category = Category.objects.create(name=name, description=description, position=position)
            for order, (dish, text, price, allergens, flags) in enumerate(dishes, 1):
                Dish.objects.create(category=category, name=dish, description=text, price=Decimal(price), position=order,
                                    allergens=allergens, vegetarian='v' in flags, spicy='p' in flags, featured='h' in flags,
                                    frozen='s' in flags)
        if esempi:
            self.examples()
        self.stdout.write(self.style.SUCCESS('Fatto. Controlla prezzi, allergeni e contatti: sono valori di esempio.'))

    def examples(self):
        today, guests = timezone.localdate(), ['Esempio Uno', 'Esempio Due', 'Esempio Tre', 'Esempio Quattro']
        for offset in range(-14, 4):
            day = today + timedelta(days=offset)
            if not hours_on(day):
                continue
            for number, name in enumerate(guests):
                past = Booking.Status.NO_SHOW if (offset + number) % 7 == 0 else Booking.Status.ARRIVED
                Booking.objects.create(name=name, phone=f'+39333000000{number}', date=day, time=time(20 + number % 2, 30 * (number // 2)),
                                       covers=2 + number, status=past if offset < 0 else Booking.Status.CONFIRMED)
        for rating, text in ((5, 'Recensione di esempio: qui si vedrà il testo scritto da un cliente.'),
                             (4, 'Recensione di esempio: si elimina da Gestione → Recensioni.')):
            Review.objects.create(name='Esempio', rating=rating, text=text, status=Review.Status.PUBLISHED)
