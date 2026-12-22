from datetime import timedelta

from django import forms
from django.contrib.auth.forms import AuthenticationForm
from django.core.exceptions import ValidationError
from django.utils import timezone

from .models import (ALLERGENS, Booking, Category, Closure, Dish, Locale, Message, OpeningHours, Review, clean_phone)


def date_input(**attrs):
    return forms.DateInput(format='%Y-%m-%d', attrs={'type': 'date', **attrs})


def time_input():
    return forms.TimeInput(format='%H:%M', attrs={'type': 'time'})


class PlainLabels:
    """Etichette senza i due punti finali."""

    def __init__(self, *args, **kwargs):
        kwargs.setdefault('label_suffix', '')
        super().__init__(*args, **kwargs)


class LoginForm(PlainLabels, AuthenticationForm):
    pass


class HoneypotMixin(forms.Form):
    """Il campo è nascosto alle persone: se arriva compilato, chi scrive è un programma."""

    website = forms.CharField(required=False, label='Lascia vuoto questo campo',
                              widget=forms.TextInput(attrs={'tabindex': '-1', 'autocomplete': 'off'}))

    def clean_website(self):
        if self.cleaned_data['website']:
            raise ValidationError('Invio non valido.')
        return ''


class PhoneField(forms.CharField):
    def __init__(self, **kwargs):
        kwargs.setdefault('widget', forms.TextInput(attrs={'type': 'tel', 'autocomplete': 'tel', 'inputmode': 'tel'}))
        super().__init__(max_length=25, **kwargs)

    def clean(self, value):
        value = super().clean(value)
        return clean_phone(value) if value else ''


class SlotForm(PlainLabels, forms.Form):
    """Primo passo: giorno e numero di persone."""

    date = forms.DateField(label='Giorno', widget=date_input())
    covers = forms.IntegerField(label='Persone', min_value=1)

    def __init__(self, *args, locale, **kwargs):
        super().__init__(*args, **kwargs)
        today = timezone.localdate()
        self.last_day = today + timedelta(days=locale.days_ahead)
        self.fields['date'].widget.attrs.update(min=today.isoformat(), max=self.last_day.isoformat())
        self.fields['covers'].max_value = locale.max_party
        self.fields['covers'].widget.attrs['max'] = locale.max_party
        self.max_party = locale.max_party

    def clean_date(self):
        day = self.cleaned_data['date']
        if not timezone.localdate() <= day <= self.last_day:
            raise ValidationError(f'Scegli un giorno da oggi al {self.last_day:%d/%m/%Y}.')
        return day

    def clean_covers(self):
        covers = self.cleaned_data['covers']
        if covers > self.max_party:
            raise ValidationError(f'Online si prenota fino a {self.max_party} persone: per gruppi più grandi chiamaci.')
        return covers


class BookingForm(HoneypotMixin, SlotForm):
    time = forms.TimeField(label='Orario', input_formats=['%H:%M'],
                           error_messages={'required': 'Scegli un orario.', 'invalid': 'Scegli un orario dall’elenco.'})
    name = forms.CharField(label='Nome e cognome', max_length=80, widget=forms.TextInput(attrs={'autocomplete': 'name'}))
    phone = PhoneField(label='Telefono')
    email = forms.EmailField(label='Email (facoltativa)', required=False,
                             widget=forms.EmailInput(attrs={'autocomplete': 'email'}))
    notes = forms.CharField(label='Note (facoltative)', max_length=300, required=False,
                            help_text='Per esempio: seggiolone, tavolo all’aperto. Per le allergie avvisa anche a voce.',
                            widget=forms.Textarea(attrs={'rows': 2}))
    privacy = forms.BooleanField(label='Ho letto l’informativa sulla privacy',
                                 error_messages={'required': 'Per prenotare serve la presa visione dell’informativa.'})
    request_id = forms.UUIDField(required=False, widget=forms.HiddenInput)


class LookupForm(PlainLabels, forms.Form):
    code = forms.CharField(label='Codice della prenotazione', max_length=20,
                           widget=forms.TextInput(attrs={'autocomplete': 'off', 'autocapitalize': 'characters'}))
    phone = PhoneField(label='Telefono usato per prenotare')

    def clean_code(self):
        return self.cleaned_data['code'].replace(' ', '').replace('-', '').upper()


class ReviewForm(PlainLabels, HoneypotMixin, forms.ModelForm):
    code = forms.CharField(label='Codice della prenotazione (facoltativo)', max_length=20, required=False,
                           help_text='Se sei stato da noi con una prenotazione, la recensione avrà il segno «Visita verificata».')

    class Meta:
        model = Review
        fields = ['name', 'rating', 'text']
        widgets = {'text': forms.Textarea(attrs={'rows': 4})}

    def clean_code(self):
        code = self.cleaned_data['code'].replace(' ', '').replace('-', '').upper()
        if not code:
            return ''
        self.booking = Booking.objects.filter(code=code, status=Booking.Status.ARRIVED, review=None).first()
        if not self.booking:
            raise ValidationError('Codice non valido, visita non ancora registrata o recensione già scritta. '
                                  'Puoi anche lasciare il campo vuoto.')
        return code


class MessageForm(PlainLabels, HoneypotMixin, forms.ModelForm):
    class Meta:
        model = Message
        fields = ['name', 'contact', 'text']
        widgets = {'text': forms.Textarea(attrs={'rows': 5})}


# ---------- gestionale ----------

class StaffBookingForm(PlainLabels, forms.ModelForm):
    phone = PhoneField(label='Telefono', required=False)
    force = forms.BooleanField(label='Salva anche oltre i posti o fuori orario', required=False)

    class Meta:
        model = Booking
        fields = ['name', 'phone', 'email', 'date', 'time', 'covers', 'table', 'source', 'status', 'notes']
        widgets = {'date': date_input(), 'time': time_input()}


class CategoryForm(PlainLabels, forms.ModelForm):
    class Meta:
        model = Category
        fields = ['name', 'description', 'position', 'visible']


class DishForm(PlainLabels, forms.ModelForm):
    allergens = forms.TypedMultipleChoiceField(label='Allergeni', choices=ALLERGENS, coerce=int, required=False,
                                               empty_value=[], widget=forms.CheckboxSelectMultiple)

    class Meta:
        model = Dish
        fields = ['category', 'name', 'description', 'price', 'allergens', 'vegetarian', 'spicy', 'frozen',
                  'available', 'featured', 'position']

    def clean_allergens(self):
        return sorted(set(self.cleaned_data['allergens']))


class PriceForm(PlainLabels, forms.Form):
    category = forms.ModelChoiceField(Category.objects.all(), label='Categoria', required=False, empty_label='Tutto il menù')
    percent = forms.DecimalField(label='Variazione (%)', min_value=-50, max_value=100, max_digits=5, decimal_places=2,
                                 help_text='Per esempio 5 per aumentare, -10 per diminuire.')
    step = forms.TypedChoiceField(label='Arrotonda a', coerce=forms.DecimalField().clean,
                                  choices=[('0.50', '50 centesimi'), ('0.10', '10 centesimi'), ('0.05', '5 centesimi'),
                                           ('1.00', '1 euro'), ('0.01', 'nessun arrotondamento')])


class ReplyForm(PlainLabels, forms.ModelForm):
    class Meta:
        model = Review
        fields = ['reply']
        widgets = {'reply': forms.Textarea(attrs={'rows': 3, 'aria-label': 'Risposta'})}


class LocaleForm(PlainLabels, forms.ModelForm):
    instagram = forms.URLField(label='Instagram', required=False, assume_scheme='https')

    class Meta:
        model = Locale
        fields = ['name', 'tagline', 'story', 'address', 'city', 'phone', 'whatsapp', 'email', 'instagram', 'cover_charge',
                  'booking_enabled', 'auto_confirm', 'seats', 'max_party', 'slot_minutes', 'stay_minutes',
                  'last_seating_minutes', 'notice_minutes', 'days_ahead', 'retention_months']
        widgets = {'story': forms.Textarea(attrs={'rows': 5})}

    def clean_instagram(self):
        url = self.cleaned_data['instagram']
        if url and not url.startswith(('https://', 'http://')):
            raise ValidationError('L’indirizzo deve iniziare con https://')
        return url


class HoursForm(PlainLabels, forms.ModelForm):
    class Meta:
        model = OpeningHours
        fields = ['weekday', 'opens', 'closes']
        widgets = {'opens': time_input(), 'closes': time_input()}

    def clean(self):
        data = super().clean()
        if data.get('opens') and data.get('opens') == data.get('closes'):
            raise ValidationError('Apertura e chiusura coincidono.')
        return data


class BaseHoursFormSet(forms.BaseModelFormSet):
    def clean(self):
        super().clean()
        if any(self.errors):
            return
        week = 7 * 1440
        ranges = []
        for form in self.forms:
            data = form.cleaned_data
            if not data or data.get('DELETE'):
                continue
            hours = OpeningHours(weekday=data['weekday'], opens=data['opens'], closes=data['closes'])
            ranges.append((hours.weekday * 1440 + hours.start, hours.weekday * 1440 + hours.end, hours))
        ranges.sort(key=lambda item: item[:2])
        for current, following in zip(ranges, ranges[1:]):
            if following[0] < current[1]:
                raise ValidationError(f'Orari sovrapposti: {current[2]} e {following[2]}.')
        if len(ranges) > 1 and ranges[-1][1] > ranges[0][0] + week:
            raise ValidationError(f'Orari sovrapposti: {ranges[-1][2]} e {ranges[0][2]}.')


HoursFormSet = forms.modelformset_factory(OpeningHours, form=HoursForm, formset=BaseHoursFormSet, extra=2, can_delete=True)


class ClosureForm(PlainLabels, forms.ModelForm):
    class Meta:
        model = Closure
        fields = ['start', 'end', 'reason']
        widgets = {'start': date_input(), 'end': date_input()}
