import re
import secrets
import uuid
from decimal import Decimal

from django.conf import settings
from django.core.exceptions import ValidationError
from django.core.validators import MaxValueValidator, MinValueValidator
from django.db import models
from django.urls import reverse
from django.utils import timezone

# I 14 allergeni dell'allegato II del Regolamento UE 1169/2011
ALLERGENS = [
    (1, 'Glutine'), (2, 'Crostacei'), (3, 'Uova'), (4, 'Pesce'), (5, 'Arachidi'), (6, 'Soia'), (7, 'Latte'),
    (8, 'Frutta a guscio'), (9, 'Sedano'), (10, 'Senape'), (11, 'Sesamo'), (12, 'Solfiti'), (13, 'Lupini'),
    (14, 'Molluschi'),
]
WEEKDAYS = list(enumerate(['Lunedì', 'Martedì', 'Mercoledì', 'Giovedì', 'Venerdì', 'Sabato', 'Domenica']))
CODE_ALPHABET = 'ABCDEFGHJKMNPQRSTUVWXYZ23456789'  # senza caratteri che si confondono al telefono


def clean_phone(value):
    """Porta un numero al formato internazionale: 333 123 4567 diventa +393331234567."""
    text = re.sub(r'[\s().\-/]', '', value or '')
    if text.startswith('00'):
        text = '+' + text[2:]
    if not text.startswith('+'):
        text = '+' + text if len(text) == 12 and text.startswith('39') else '+39' + text
    if not re.fullmatch(r'\+[1-9][0-9]{7,14}', text):
        raise ValidationError('Inserisci un numero di telefono valido, per esempio 333 123 4567.')
    return text


def validate_allergens(value):
    valid = {code for code, _ in ALLERGENS}
    if not isinstance(value, list) or any(type(code) is not int or code not in valid for code in value):
        raise ValidationError('Allergeni non validi.')


def new_code():
    return ''.join(secrets.choice(CODE_ALPHABET) for _ in range(8))


def new_token():
    return secrets.token_urlsafe(18)


def between(low, high):
    return [MinValueValidator(low), MaxValueValidator(high)]


class Locale(models.Model):
    """Dati del locale e regole per le prenotazioni: una sola riga, modificabile dal gestionale."""

    name = models.CharField('nome', max_length=80, default='La tua pizzeria')
    tagline = models.CharField('frase di presentazione', max_length=140, blank=True)
    story = models.TextField('chi siamo', max_length=2000, blank=True)
    address = models.CharField('indirizzo', max_length=120, blank=True)
    city = models.CharField('CAP e città', max_length=80, default='90100 Palermo')
    phone = models.CharField('telefono', max_length=30, blank=True)
    whatsapp = models.CharField('WhatsApp', max_length=30, blank=True)
    email = models.EmailField('email', blank=True)
    instagram = models.URLField('Instagram', blank=True)
    cover_charge = models.DecimalField('coperto (€)', max_digits=4, decimal_places=2, default=0,
                                       validators=between(0, 20))

    booking_enabled = models.BooleanField('prenotazioni online aperte', default=True)
    auto_confirm = models.BooleanField('conferma automatica', default=True,
                                       help_text='Se disattivata, ogni prenotazione online resta in attesa finché non la confermi.')
    seats = models.PositiveSmallIntegerField('posti prenotabili', default=40, validators=between(1, 1000))
    max_party = models.PositiveSmallIntegerField('persone al massimo per prenotazione online', default=10,
                                                 validators=between(1, 200))
    slot_minutes = models.PositiveSmallIntegerField('un orario ogni', default=30,
                                                    choices=[(15, '15 minuti'), (30, '30 minuti'), (60, '60 minuti')])
    stay_minutes = models.PositiveSmallIntegerField('durata media di un tavolo (minuti)', default=90,
                                                    validators=between(30, 300))
    last_seating_minutes = models.PositiveSmallIntegerField('ultimo ingresso prima della chiusura (minuti)', default=45,
                                                            validators=between(0, 240))
    notice_minutes = models.PositiveSmallIntegerField('preavviso minimo (minuti)', default=60,
                                                      validators=between(0, 2880))
    days_ahead = models.PositiveSmallIntegerField('prenotabile fino a (giorni)', default=60, validators=between(1, 365))
    retention_months = models.PositiveSmallIntegerField('conserva i dati dei clienti per (mesi)', default=12,
                                                        validators=between(1, 60))

    class Meta:
        verbose_name = verbose_name_plural = 'locale'

    def __str__(self):
        return self.name

    def save(self, *args, **kwargs):
        self.pk = 1
        super().save(*args, **kwargs)

    def clean(self):
        for field in ('phone', 'whatsapp'):
            if getattr(self, field):
                try:
                    clean_phone(getattr(self, field))
                except ValidationError as error:
                    raise ValidationError({field: error.messages})
        if self.max_party and self.seats and self.max_party > self.seats:
            raise ValidationError({'max_party': 'Non può superare i posti prenotabili.'})

    @classmethod
    def load(cls):
        return cls.objects.get_or_create(pk=1)[0]

    @property
    def phone_link(self):
        return clean_phone(self.phone) if self.phone else ''

    @property
    def whatsapp_link(self):
        return f'https://wa.me/{clean_phone(self.whatsapp)[1:]}' if self.whatsapp else ''


class OpeningHours(models.Model):
    weekday = models.PositiveSmallIntegerField('giorno', choices=WEEKDAYS)
    opens = models.TimeField('apre')
    closes = models.TimeField('chiude')

    class Meta:
        ordering = ['weekday', 'opens']
        verbose_name, verbose_name_plural = 'orario', 'orari'

    def __str__(self):
        return f'{self.get_weekday_display()} {self.opens:%H:%M}–{self.closes:%H:%M}'

    @property
    def start(self):
        return self.opens.hour * 60 + self.opens.minute

    @property
    def end(self):
        """Minuti dalla mezzanotte del giorno di apertura; oltre 1440 se si chiude dopo mezzanotte."""
        end = self.closes.hour * 60 + self.closes.minute
        return end if end > self.start else end + 1440


class Closure(models.Model):
    start = models.DateField('dal')
    end = models.DateField('al')
    reason = models.CharField('motivo', max_length=80, blank=True)

    class Meta:
        ordering = ['start']
        verbose_name, verbose_name_plural = 'chiusura', 'chiusure'

    def __str__(self):
        return f'{self.start:%d/%m/%Y}–{self.end:%d/%m/%Y} {self.reason}'.strip()

    def clean(self):
        if self.start and self.end and self.end < self.start:
            raise ValidationError({'end': 'La fine viene prima dell’inizio.'})


class Category(models.Model):
    name = models.CharField('nome', max_length=60, unique=True)
    description = models.CharField('descrizione', max_length=200, blank=True)
    position = models.PositiveSmallIntegerField('ordine', default=0)
    visible = models.BooleanField('visibile sul sito', default=True)

    class Meta:
        ordering = ['position', 'name']
        verbose_name, verbose_name_plural = 'categoria', 'categorie'

    def __str__(self):
        return self.name


class Dish(models.Model):
    category = models.ForeignKey(Category, on_delete=models.PROTECT, related_name='dishes', verbose_name='categoria')
    name = models.CharField('nome', max_length=80)
    description = models.CharField('ingredienti', max_length=300, blank=True)
    price = models.DecimalField('prezzo (€)', max_digits=6, decimal_places=2,
                                validators=between(Decimal('0.01'), Decimal('999.99')))
    allergens = models.JSONField('allergeni', default=list, blank=True, validators=[validate_allergens])
    vegetarian = models.BooleanField('vegetariano', default=False)
    spicy = models.BooleanField('piccante', default=False)
    frozen = models.BooleanField('contiene prodotti surgelati', default=False)
    available = models.BooleanField('disponibile', default=True)
    featured = models.BooleanField('in evidenza nella home', default=False)
    position = models.PositiveSmallIntegerField('ordine', default=0)

    class Meta:
        ordering = ['category', 'position', 'name']
        constraints = [models.UniqueConstraint(fields=['category', 'name'], name='unique_dish_in_category')]
        verbose_name, verbose_name_plural = 'piatto', 'piatti'

    def __str__(self):
        return self.name

    @property
    def allergen_names(self):
        names = dict(ALLERGENS)
        return [names[code] for code in self.allergens if code in names]


class PriceChange(models.Model):
    dish = models.ForeignKey(Dish, on_delete=models.CASCADE, related_name='price_changes')
    old = models.DecimalField(max_digits=6, decimal_places=2)
    new = models.DecimalField(max_digits=6, decimal_places=2)
    user = models.ForeignKey(settings.AUTH_USER_MODEL, null=True, on_delete=models.SET_NULL)
    created_at = models.DateTimeField(auto_now_add=True)

    class Meta:
        ordering = ['-created_at', '-pk']


class Booking(models.Model):
    class Status(models.TextChoices):
        PENDING = 'attesa', 'In attesa'
        CONFIRMED = 'confermata', 'Confermata'
        ARRIVED = 'arrivata', 'Arrivata'
        CANCELLED = 'annullata', 'Annullata'
        NO_SHOW = 'assente', 'Non venuta'

    class Source(models.TextChoices):
        WEB = 'web', 'Sito'
        PHONE = 'telefono', 'Telefono'
        DOOR = 'locale', 'Di persona'

    ACTIVE = (Status.PENDING, Status.CONFIRMED, Status.ARRIVED)

    code = models.CharField('codice', max_length=8, unique=True, default=new_code, editable=False)
    token = models.CharField(max_length=32, unique=True, default=new_token, editable=False)
    request_id = models.UUIDField(unique=True, default=uuid.uuid4, editable=False)
    name = models.CharField('nome', max_length=80)
    phone = models.CharField('telefono', max_length=20)
    email = models.EmailField('email', blank=True)
    date = models.DateField('giorno')
    time = models.TimeField('ora')
    covers = models.PositiveSmallIntegerField('persone', validators=between(1, 1000))
    notes = models.CharField('note', max_length=300, blank=True)
    table = models.CharField('tavolo', max_length=20, blank=True)
    status = models.CharField('stato', max_length=10, choices=Status.choices, default=Status.CONFIRMED)
    source = models.CharField('origine', max_length=10, choices=Source.choices, default=Source.WEB)
    created_at = models.DateTimeField(auto_now_add=True)

    class Meta:
        ordering = ['date', 'time', 'pk']
        indexes = [models.Index(fields=['date', 'status']), models.Index(fields=['phone'])]
        constraints = [models.CheckConstraint(condition=models.Q(covers__gte=1), name='covers_positive')]
        verbose_name, verbose_name_plural = 'prenotazione', 'prenotazioni'

    def __str__(self):
        return f'{self.name}, {self.covers} pers., {self.date:%d/%m/%Y} {self.time:%H:%M}'

    def get_absolute_url(self):
        return reverse('booking_detail', args=[self.token])

    @property
    def start(self):
        return self.time.hour * 60 + self.time.minute

    @property
    def starts_at(self):
        return timezone.make_aware(timezone.datetime.combine(self.date, self.time))

    @property
    def is_active(self):
        return self.status in self.ACTIVE

    @property
    def can_be_cancelled(self):
        return self.status in (self.Status.PENDING, self.Status.CONFIRMED) and self.starts_at > timezone.now()


class Review(models.Model):
    class Status(models.TextChoices):
        PENDING = 'attesa', 'Da leggere'
        PUBLISHED = 'pubblicata', 'Pubblicata'
        HIDDEN = 'nascosta', 'Nascosta'

    name = models.CharField('nome', max_length=60)
    rating = models.PositiveSmallIntegerField('voto', choices=[(n, f'{n} su 5') for n in range(5, 0, -1)])
    text = models.TextField('recensione', max_length=1000)
    reply = models.TextField('risposta', max_length=1000, blank=True)
    status = models.CharField(max_length=10, choices=Status.choices, default=Status.PENDING)
    booking = models.OneToOneField(Booking, null=True, blank=True, on_delete=models.SET_NULL, related_name='review')
    verified = models.BooleanField(default=False)
    created_at = models.DateTimeField(auto_now_add=True)

    class Meta:
        ordering = ['-created_at', '-pk']
        constraints = [models.CheckConstraint(condition=models.Q(rating__range=(1, 5)), name='rating_1_5')]
        verbose_name, verbose_name_plural = 'recensione', 'recensioni'

    def __str__(self):
        return f'{self.name}: {self.rating}/5'


class Message(models.Model):
    name = models.CharField('nome', max_length=80)
    contact = models.CharField('email o telefono', max_length=120)
    text = models.TextField('messaggio', max_length=1500)
    read = models.BooleanField(default=False)
    created_at = models.DateTimeField(auto_now_add=True)

    class Meta:
        ordering = ['read', '-created_at']
        verbose_name, verbose_name_plural = 'messaggio', 'messaggi'

    def __str__(self):
        return f'{self.name}: {self.text[:40]}'


class Attempt(models.Model):
    """Invii recenti per limitare gli abusi. L'indirizzo è salvato solo cifrato, per un giorno."""

    key = models.CharField(max_length=64)
    created_at = models.DateTimeField(default=timezone.now, db_index=True)

    class Meta:
        indexes = [models.Index(fields=['key', 'created_at'])]


class FailedLogin(models.Model):
    """Accessi falliti degli ultimi 30 giorni. La password provata non si salva mai."""
    ip = models.CharField('indirizzo', max_length=45)
    username = models.CharField('nome utente', max_length=150)
    created_at = models.DateTimeField('quando', default=timezone.now, db_index=True)

    class Meta:
        indexes = [models.Index(fields=['ip', 'created_at']), models.Index(fields=['username', 'created_at'])]


class AccessAlert(models.Model):
    """Più di 5 tentativi falliti di fila."""
    ip = models.CharField('indirizzo', max_length=45)
    username = models.CharField('nome utente', max_length=150)
    created_at = models.DateTimeField('quando', default=timezone.now)
    seen = models.BooleanField('visto dal titolare', default=False)

    class Meta:
        ordering = ('-created_at', '-pk')
        verbose_name, verbose_name_plural = 'avviso di accesso', 'avvisi di accesso'

    def __str__(self):
        return f'{self.username} da {self.ip}'
