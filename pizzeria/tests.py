import csv
import io
import json
import os
import random
import re
import subprocess
import sys
import uuid
from datetime import date, datetime, time, timedelta
from decimal import Decimal
from unittest import mock

from django.conf import settings
from django.contrib.auth.models import User
from django.core import mail
from django.core.exceptions import ValidationError
from django.core.management import CommandError, call_command
from django.db import connection
from django.test import RequestFactory, TestCase, override_settings
from django.urls import reverse
from django.utils import timezone

from . import accessi, services
from .models import (AccessAlert, Attempt, FailedLogin, Booking, Category, Closure, Dish, Locale, Message, OpeningHours, PriceChange, Review,
                     clean_phone)

Status = Booking.Status
WEDNESDAY = date(2030, 5, 15)
NOW = timezone.make_aware(datetime(2030, 5, 14, 10, 0))  # martedì


class Base(TestCase):
    def setUp(self):
        clock = mock.patch('django.utils.timezone.now', return_value=NOW)
        clock.start()
        self.addCleanup(clock.stop)
        self.locale = Locale(name='Prova', seats=10, max_party=8, address='Via Prova 1', phone='091 123 4567')
        self.locale.save()
        for weekday in range(7):
            OpeningHours.objects.create(weekday=weekday, opens=time(19), closes=time(23, 30))
        self.staff = User.objects.create_user('staff', password='pw-Test-12345', is_staff=True)

    def data(self, **changes):
        return {'date': WEDNESDAY, 'time': time(20), 'covers': 2, 'name': 'Anna', 'phone': '+393331234567',
                'email': '', 'notes': '', **changes}

    def post(self, **changes):
        data = self.data(privacy='on', request_id=str(uuid.uuid4()), **changes)
        return self.client.post('/prenota/', {**data, 'date': data['date'], 'time': f"{data['time']:%H:%M}"})

    def make(self, **changes):
        return Booking.objects.create(**self.data(**changes))


class PhoneTests(TestCase):
    def test_formats(self):
        for text in ('333 123 4567', '+39 333-1234567', '0039 3331234567', '393331234567', '(333) 123.4567'):
            self.assertEqual(clean_phone(text), '+393331234567')
        self.assertEqual(clean_phone('391 234 5678'), '+393912345678')
        self.assertEqual(clean_phone('091 123456'), '+39091123456')
        for text in ('', 'abc', '12', '٣٣٣١٢٣٤٥٦٧', '3' * 30, '+0123456789', None):
            with self.assertRaises(ValidationError):
                clean_phone(text)


class HoursTests(Base):
    def at(self, *args):
        return services.opening_status(timezone.make_aware(datetime(*args)))

    def test_open_and_next_opening(self):
        self.assertEqual(self.at(2030, 5, 15, 20, 0)[0], True)
        self.assertEqual(self.at(2030, 5, 15, 23, 30)[0], False)
        is_open, moment = self.at(2030, 5, 15, 10, 0)
        self.assertEqual((is_open, timezone.localtime(moment).hour), (False, 19))

    def test_after_midnight_belongs_to_the_day_before(self):
        OpeningHours.objects.filter(weekday=2).update(closes=time(1))
        self.assertTrue(self.at(2030, 5, 16, 0, 30)[0])
        self.assertFalse(self.at(2030, 5, 16, 1, 0)[0])
        self.assertLessEqual(max(s.time for s in services.slots(WEDNESDAY, 2)), time(23, 59))

    def test_closures_and_no_hours(self):
        Closure.objects.create(start=WEDNESDAY, end=WEDNESDAY, reason='Ferie')
        self.assertEqual(services.slots(WEDNESDAY, 2), [])
        self.assertContains(self.client.get(f'/prenota/?date={WEDNESDAY}&covers=2'), 'Ferie')
        OpeningHours.objects.all().delete()
        self.assertEqual(self.at(2030, 5, 15, 10, 0), (False, None))
        for url in ('/', '/contatti/', '/prenota/'):
            self.assertEqual(self.client.get(url).status_code, 200)

    def test_daylight_saving_days(self):
        for day in (date(2030, 3, 31), date(2030, 10, 27)):
            now = timezone.make_aware(datetime(day.year, day.month, day.day, 9))
            self.assertTrue(any(s.available for s in services.slots(day, 2, now=now)))


class BookingTests(Base):
    def test_capacity_counts_people_seated_at_the_same_time(self):
        self.make(time=time(19), covers=6)       # fino alle 20:30
        self.make(time=time(20, 30), covers=6)   # stesso tavolo, dopo
        free = {s.time: s.free for s in services.slots(WEDNESDAY, 1)}
        self.assertEqual((free[time(19)], free[time(20)], free[time(20, 30)], free[time(22)]), (4, 4, 4, 10))
        services.book_online(**self.data(covers=4, phone='+393330000001'))
        with self.assertRaises(services.BookingError):
            services.book_online(**self.data(covers=1, phone='+393330000002'))

    def test_never_over_capacity_with_random_requests(self):
        rng = random.Random(3)
        times = [s.time for s in services.slots(WEDNESDAY, 1)]
        for n in range(150):
            try:
                booking = services.book_online(**self.data(time=rng.choice(times), covers=rng.randint(1, 8), phone=f'+39333{n:07d}'))
                if rng.random() < .3:
                    services.cancel_by_customer(booking.token)
            except services.BookingError:
                pass
        active = Booking.objects.filter(status__in=Booking.ACTIVE)
        for minute in range(19 * 60, 25 * 60):
            seated = sum(b.covers for b in active if b.start <= minute < b.start + self.locale.stay_minutes)
            self.assertLessEqual(seated, 10)
        self.assertGreater(active.count(), 3)

    def test_booking_from_the_site(self):
        response = self.post()
        booking = Booking.objects.get()
        self.assertRedirects(response, booking.get_absolute_url())
        self.assertEqual((booking.status, booking.phone, booking.source), (Status.CONFIRMED, '+393331234567', 'web'))
        page = self.client.get(booking.get_absolute_url())
        self.assertContains(page, booking.code)
        self.assertEqual(page['Cache-Control'], 'no-store')

    def test_manual_confirmation(self):
        Locale.objects.update(auto_confirm=False)
        self.post()
        self.assertEqual(Booking.objects.get().status, Status.PENDING)

    def test_double_click_and_back_button(self):
        request_id = uuid.uuid4()
        first = services.book_online(**self.data(request_id=request_id))
        self.assertEqual(services.book_online(**self.data(request_id=request_id)), first)
        other = services.book_online(**self.data(request_id=request_id, time=time(21)))
        self.assertNotEqual(other, first)
        self.assertEqual(Booking.objects.count(), 2)

    def test_wrong_requests_are_refused(self):
        wrong = [{'covers': 0}, {'covers': -1}, {'covers': 9}, {'covers': 10 ** 30}, {'date': '2030-02-31'}, {'date': 'x'},
                 {'date': WEDNESDAY - timedelta(days=3)}, {'date': WEDNESDAY + timedelta(days=400)}, {'time': time(20, 7)},
                 {'time': time(12)}, {'phone': '12'}, {'name': ''}, {'name': 'x' * 200}, {'name': 'a\x00b'},
                 {'notes': 'x' * 400}, {'email': 'no'}, {'website': 'spam'}]
        for changes in wrong:
            with self.subTest(changes):
                self.assertEqual(self.post(**changes).status_code, 200)
        self.assertEqual(self.client.post('/prenota/', {}).status_code, 200)
        self.assertEqual(Booking.objects.count(), 0)

    def test_notice_and_suspension(self):
        today = NOW.date()
        late = timezone.make_aware(datetime(2030, 5, 14, 19, 30))
        available = [s.time for s in services.slots(today, 2, now=late) if s.available]
        self.assertEqual(min(available), time(20, 30))
        Locale.objects.update(booking_enabled=False)
        self.assertEqual(self.post().status_code, 200)
        self.assertEqual(Booking.objects.count(), 0)

    def test_limits_per_phone(self):
        for hour in (19, 20, 21):
            services.book_online(**self.data(time=time(hour)))
        with self.assertRaisesMessage(services.BookingError, 'già 3'):
            services.book_online(**self.data(time=time(22)))

    def test_one_address_cannot_fill_the_evening(self):
        for n in range(5):
            self.assertEqual(self.post(covers=1, phone=f'+39333000001{n}').status_code, 302)
        self.assertContains(self.post(covers=1, phone='+393330000020'), 'Troppi invii')
        self.assertEqual(Booking.objects.count(), 5)
        self.client.defaults['REMOTE_ADDR'] = '203.0.113.7'  # un altro cliente prenota lo stesso
        self.assertEqual(self.post(covers=1, phone='+393330000021').status_code, 302)

    def test_lookup_and_cancel(self):
        booking = self.make()
        good = {'code': f'{booking.code[:4].lower()} {booking.code[4:]}', 'phone': '333 123 4567'}
        self.assertRedirects(self.client.post('/prenotazione/', good), booking.get_absolute_url())
        self.assertContains(self.client.post('/prenotazione/', {**good, 'phone': '3330000000'}), 'Nessuna prenotazione')
        url = reverse('booking_cancel', args=[booking.token])
        self.assertEqual(self.client.get(url).status_code, 405)
        self.client.post(url)
        booking.refresh_from_db()
        self.assertEqual(booking.status, Status.CANCELLED)
        self.assertContains(self.client.post(url, follow=True), 'non si può più annullare')
        self.assertEqual(self.client.get('/prenotazione/inventato/').status_code, 404)

    def test_past_or_arrived_booking_cannot_be_cancelled(self):
        for changes in ({'date': NOW.date() - timedelta(days=1)}, {'status': Status.ARRIVED}):
            booking = self.make(**changes)
            with self.assertRaises(services.BookingError):
                services.cancel_by_customer(booking.token)

    def test_lookup_is_throttled(self):
        booking = self.make()
        for _ in range(5):
            self.client.post('/prenotazione/', {'code': 'AAAAAAAA', 'phone': '3331234567'})
        self.assertFalse(AccessAlert.objects.exists())
        with self.assertLogs('accessi', 'WARNING'):
            for _ in range(4):
                page = self.client.post('/prenotazione/', {'code': booking.code, 'phone': '3331234567'})
                self.assertContains(page, 'Troppi invii')
        self.assertEqual(AccessAlert.objects.count(), 1)

    def test_customers_see_only_their_own_booking(self):
        mine, other = self.make(name='Rosalia'), self.make(name='Santina', phone='3339999999')
        page = self.client.post('/prenotazione/', {'code': mine.code, 'phone': mine.phone}, follow=True)
        self.assertContains(page, mine.code)
        self.assertNotContains(page, other.code)
        self.assertNotContains(page, 'Santina')
        # Codice giusto e telefono di un altro, numeri al posto del codice segreto: niente
        self.assertNotContains(self.client.post('/prenotazione/', {'code': other.code, 'phone': mine.phone}, follow=True), 'Santina')
        for guess in (other.pk, other.code, other.token[:-1], other.token.swapcase()):
            for method, page in ((self.client.get, ''), (self.client.post, 'annulla/'), (self.client.get, 'calendario.ics')):
                self.assertEqual(method(f'/prenotazione/{guess}/{page}').status_code, 404, (guess, page))
        other.refresh_from_db()
        self.assertTrue(other.is_active)

    @override_settings(BEHIND_PROXY=True)
    def test_throttle_uses_the_address_added_by_the_proxy(self):
        for n in range(5):
            self.client.post('/prenotazione/', {'code': 'A', 'phone': '3331234567'}, HTTP_X_FORWARDED_FOR=f'9.9.9.{n}, 1.1.1.1')
        blocked = self.client.post('/prenotazione/', {'code': 'A', 'phone': '3331234567'}, HTTP_X_FORWARDED_FOR='8.8.8.8, 1.1.1.1')
        self.assertContains(blocked, 'Troppi invii')
        other = self.client.post('/prenotazione/', {'code': 'A', 'phone': '3331234567'}, HTTP_X_FORWARDED_FOR='2.2.2.2')
        self.assertNotContains(other, 'Troppi invii')
        self.assertFalse(Attempt.objects.filter(key__contains='1.1.1.1').exists())

    @override_settings(BEHIND_PROXY=True, CLIENT_IP_HEADER='HTTP_CF_CONNECTING_IP')
    def test_throttle_uses_the_cloudflare_address(self):
        proxy = {'HTTP_X_FORWARDED_FOR': '9.9.9.9, 10.0.0.1'}  # uguale per tutti: è l'indirizzo del proxy
        for _ in range(5):
            self.client.post('/prenotazione/', {'code': 'A', 'phone': '3331234567'}, HTTP_CF_CONNECTING_IP='1.1.1.1', **proxy)
        for ip, stopped in (('1.1.1.1', True), ('2.2.2.2', False)):
            page = self.client.post('/prenotazione/', {'code': 'A', 'phone': '3331234567'}, HTTP_CF_CONNECTING_IP=ip, **proxy)
            self.assertEqual('Troppi invii' in page.content.decode(), stopped, ip)

    def test_demo_says_so_and_stays_out_of_search_engines(self):
        for demo in (False, True):
            with override_settings(DEMO=demo):
                page = self.client.get('/')
                self.assertEqual('Sito dimostrativo' in page.content.decode(), demo)
                self.assertEqual(page.headers.get('X-Robots-Tag'), 'noindex' if demo else None)

    def test_calendar_file(self):
        Locale.objects.update(name='Pizza, sfincione; e basta', address='Via lunghissima ' + 'è' * 60)
        booking = self.make()
        body = self.client.get(reverse('booking_calendar', args=[booking.token])).content
        self.assertIn(b'DTSTART:20300515T180000Z\r\n', body)  # le 20 in Italia, ora legale
        self.assertIn(b'Pizza\\, sfincione\\; e basta', body)
        self.assertTrue(all(len(line) <= 75 for line in body.split(b'\r\n')))
        body.decode()

    def test_email_only_if_configured_and_never_blocking(self):
        with self.captureOnCommitCallbacks(execute=True):
            services.book_online(**self.data(email='a@example.com'))
        self.assertEqual(len(mail.outbox), 0)
        with override_settings(EMAIL_HOST='smtp.example.com'):
            with self.captureOnCommitCallbacks(execute=True):
                services.book_online(**self.data(email='a@example.com', time=time(21)))
            self.assertIn('ore 21:00', mail.outbox[0].body)
            with mock.patch('pizzeria.services.send_mail', side_effect=OSError), self.assertLogs('pizzeria.services', 'ERROR'):
                with self.captureOnCommitCallbacks(execute=True):
                    services.book_online(**self.data(email='a@example.com', time=time(22)))
        self.assertEqual(Booking.objects.count(), 3)


class PublicTests(Base):
    def test_menu(self):
        shown, hidden = (Category.objects.create(name=n, visible=v) for n, v in (('Pizze', True), ('Prove', False)))
        Dish.objects.create(category=shown, name='Norma', price=Decimal('8.50'), allergens=[1, 7])
        Dish.objects.create(category=shown, name='Finita', price=5, available=False, featured=True)
        Dish.objects.create(category=hidden, name='Segreta', price=5, featured=True)
        page = self.client.get('/menu/')
        self.assertContains(page, '8,50 €')
        self.assertContains(page, 'Glutine, Latte')
        for url in ('/', '/menu/'):
            self.assertNotContains(self.client.get(url), 'Finita')
            self.assertNotContains(self.client.get(url), 'Segreta')

    def test_reviews_need_approval_and_are_escaped(self):
        data = {'name': 'Ugo', 'rating': 5, 'text': '<script>alert(1)</script>'}
        self.assertRedirects(self.client.post('/recensioni/', data), '/recensioni/')
        self.assertNotContains(self.client.get('/recensioni/'), 'alert(1)')
        Review.objects.update(status='pubblicata')
        self.assertContains(self.client.get('/recensioni/'), '&lt;script&gt;alert(1)')
        for rating in (0, 6, 'x', ''):
            self.client.post('/recensioni/', {**data, 'rating': rating})
        self.assertEqual(Review.objects.count(), 1)

    def test_verified_review_only_once_and_only_after_the_visit(self):
        booking = self.make()
        data = {'name': 'Ugo', 'rating': 4, 'text': 'Buona', 'code': booking.code}
        self.assertContains(self.client.post('/recensioni/', data), 'visita non ancora registrata')
        Booking.objects.update(status=Status.ARRIVED)
        self.client.post('/recensioni/', data)
        self.assertTrue(Review.objects.get().verified)
        self.client.post('/recensioni/', data)
        self.assertEqual(Review.objects.count(), 1)

    def test_average(self):
        for rating in (5, 4, 4):
            Review.objects.create(name='A', rating=rating, text='x', status='pubblicata')
        Review.objects.create(name='A', rating=1, text='x')
        summary = services.rating_summary()
        self.assertEqual((round(summary['average'], 2), summary['count'], summary['rows'][1]), (4.33, 3, (4, 2)))
        self.assertContains(self.client.get('/recensioni/'), '4,3')

    def test_messages(self):
        data = {'name': 'Ugo', 'contact': 'ugo@example.com', 'text': 'Ciao'}
        for _ in range(7):
            self.client.post('/contatti/', data)
        self.assertEqual(Message.objects.count(), 5)  # il resto lo ferma il limite
        self.client.post('/contatti/', {**data, 'website': 'x'})
        self.assertEqual(Message.objects.count(), 5)

    def test_structured_data_cannot_break_the_page(self):
        Locale.objects.update(name='</script><b>Ciao & "ok"')
        html = self.client.get('/').content.decode()
        data = re.search(r'ld\+json">(.*?)</script>', html, re.S)[1]
        self.assertEqual(json.loads(data)['name'], '</script><b>Ciao & "ok"')

    def test_headers(self):
        page = self.client.get('/')
        self.assertIn("default-src 'self'", page['Content-Security-Policy'])
        self.assertEqual(page['X-Frame-Options'], 'DENY')


class ManageTests(Base):
    def setUp(self):
        super().setUp()
        self.category = Category.objects.create(name='Pizze')
        self.dish = Dish.objects.create(category=self.category, name='Norma', price=Decimal('8.50'))
        self.client.force_login(self.staff)

    def test_everything_is_closed_to_others(self):
        from .urls import staff
        cliente = User.objects.create_user('cliente', password='pw-Test-12345')
        self.assertGreater(len(staff), 20)
        for pattern in staff:
            path = str(pattern.pattern)
            if path in ('accesso/', 'uscita/'):
                continue
            url = '/gestione/' + path.replace('<int:pk>', '1').replace('<str:kind>', 'piatto')
            self.client.logout()
            for method in (self.client.get, self.client.post):
                self.assertEqual(method(url).status_code, 404, url)
            self.client.force_login(cliente)
            for method in (self.client.get, self.client.post):
                self.assertEqual(method(url).status_code, 404, url)

    def test_status_changes(self):
        booking = self.make(covers=8)
        url = reverse('booking_status', args=[booking.pk])
        self.assertEqual(self.client.get(url).status_code, 405)
        self.assertEqual(self.client.post(url, {'status': 'boh'}).status_code, 400)
        self.client.post(url, {'status': 'annullata'})
        other = self.make(covers=8, phone='+393330000009')
        self.assertContains(self.client.post(url, {'status': 'confermata'}, follow=True), 'Posti insufficienti')
        other.delete()
        self.client.post(url, {'status': 'confermata'})
        booking.refresh_from_db()
        self.assertEqual(booking.status, Status.CONFIRMED)
        self.assertRedirects(self.client.post(url, {'status': 'arrivata', 'next': 'https://evil.example/'}),
                             reverse('manage_bookings'))

    def test_staff_booking_needs_force_to_overbook(self):
        self.make(covers=8)
        data = {**self.data(covers=4, name='Gruppo', phone=''), 'time': '20:10', 'source': 'telefono', 'status': 'confermata'}
        self.assertContains(self.client.post(reverse('booking_new'), data), 'ne restano 2')
        self.client.post(reverse('booking_new'), {**data, 'force': 'on'})
        booking = Booking.objects.get(name='Gruppo')
        page = self.client.get(reverse('booking_edit', args=[booking.pk]))
        self.assertContains(page, 'value="2030-05-15"')
        self.assertContains(page, 'value="20:10"')
        self.assertContains(self.client.post(reverse('booking_new'), {**data, 'time': '10:00'}), 'il locale è chiuso')

    def test_no_show_history(self):
        self.make(date=WEDNESDAY - timedelta(days=20), status=Status.NO_SHOW)
        self.make()
        self.assertContains(self.client.get(f'/gestione/prenotazioni/?giorno={WEDNESDAY}'), '1 volta non venuto')

    def test_strange_filters(self):
        for query in ('giorno=2030-02-31', 'giorno=boh', 'giorno=0001-01-01', 'giorno=9999-12-31', 'q=%00', 'q=%27%22%3B--',
                      'page=-1', 'page=x', 'stato=boh', 'q=333'):
            self.assertEqual(self.client.get(f'/gestione/prenotazioni/?{query}').status_code, 200, query)
            self.assertEqual(self.client.get(f'/gestione/prenotazioni/esporta.csv?{query}').status_code, 200, query)
        for value in ('²', '9' * 30, '-1', 'x'):
            self.assertEqual(self.client.get('/gestione/piatti/nuovo/', {'categoria': value}).status_code, 200)

    def test_csv_blocks_formulas(self):
        self.make(name='=HYPERLINK("http://evil")', notes=' +1;"a"\nb')
        text = self.client.get(f'/gestione/prenotazioni/esporta.csv?giorno={WEDNESDAY}').content.decode('utf-8-sig')
        row = list(csv.reader(io.StringIO(text), delimiter=';'))[1]
        self.assertEqual((row[2][0], row[3], row[10][0]), ("'", "'+393331234567", "'"))

    def test_price_history_and_bulk_change(self):
        data = {'category': self.category.pk, 'name': 'Norma', 'price': '9.00', 'allergens': [7, 1], 'position': 0, 'available': 'on'}
        self.client.post(reverse('dish_edit', args=[self.dish.pk]), data)
        change = PriceChange.objects.get()
        self.assertEqual((change.old, change.new, change.user), (Decimal('8.50'), Decimal('9.00'), self.staff))
        self.dish.refresh_from_db()
        self.assertEqual(self.dish.allergens, [1, 7])
        form = {'category': '', 'percent': '10', 'step': '0.50'}
        page = self.client.post(reverse('manage_prices'), form)
        self.assertEqual(page.context['rows'][0][1], Decimal('10.00'))
        apply = {**form, 'apply': '1', 'fingerprint': page.context['fingerprint']}
        self.client.post(reverse('manage_prices'), apply)
        self.assertContains(self.client.post(reverse('manage_prices'), apply), 'i prezzi sono cambiati')
        self.dish.refresh_from_db()
        self.assertEqual(self.dish.price, Decimal('10.00'))

    def test_bulk_prices_stay_valid(self):
        for percent, step in ((-50, '1.00'), (100, '0.01'), (0, '0.05')):
            for price in ('0.01', '0.05', '999.99', '8.47'):
                self.dish.price = Decimal(price)
                new = services.price_preview([self.dish], Decimal(percent), Decimal(step))[0][1]
                self.assertTrue(Decimal('0.01') <= new <= Decimal('999.99'))

    def test_wrong_dishes_are_refused(self):
        good = {'category': self.category.pk, 'name': 'Nuova', 'price': '5', 'position': 0}
        for changes in ({'price': '-1'}, {'price': '0'}, {'price': '1000'}, {'price': 'NaN'}, {'price': '1.234'},
                        {'allergens': [15]}, {'allergens': ['x']}, {'category': 99}, {'name': 'Norma'}):
            self.assertEqual(self.client.post(reverse('dish_new'), {**good, **changes}).status_code, 200, changes)
        self.assertEqual(Dish.objects.count(), 1)

    def test_category_with_dishes_is_protected(self):
        url = reverse('manage_delete', args=['categoria', self.category.pk])
        self.assertContains(self.client.post(url, follow=True), 'contiene ancora')
        self.assertEqual(self.client.get('/gestione/elimina/utente/1/').status_code, 404)

    def hours(self, *rows):
        data = {'form-TOTAL_FORMS': len(rows), 'form-INITIAL_FORMS': 0}
        for n, (weekday, opens, closes) in enumerate(rows):
            data |= {f'form-{n}-weekday': weekday, f'form-{n}-opens': opens, f'form-{n}-closes': closes}
        return self.client.post(reverse('manage_hours'), data)

    def test_hours(self):
        OpeningHours.objects.all().delete()
        for rows in ([(0, '19:00', '23:00'), (0, '22:00', '23:30')], [(0, '19:00', '02:00'), (1, '01:00', '03:00')],
                     [(6, '19:00', '02:00'), (0, '01:00', '03:00')], [(0, '19:00', '19:00')]):
            self.assertEqual(self.hours(*rows).status_code, 200, rows)
        self.assertEqual(self.hours((0, '12:00', '15:00'), (0, '19:00', '01:00')).status_code, 302)
        self.assertEqual(OpeningHours.objects.count(), 2)

    def test_closure_warns_about_bookings(self):
        self.make()
        data = {'start': WEDNESDAY, 'end': WEDNESDAY + timedelta(days=2)}
        self.assertContains(self.client.post(reverse('manage_hours'), data, follow=True), 'in quei giorni: 1')
        self.assertEqual(self.client.post(reverse('manage_hours'), {**data, 'end': WEDNESDAY - timedelta(days=1)}).status_code, 200)

    def test_settings(self):
        from .forms import LocaleForm
        data = {**LocaleForm(instance=Locale.load()).initial, 'booking_enabled': 'on'}
        for changes in ({'seats': 0}, {'max_party': 50}, {'slot_minutes': 7}, {'phone': 'x'}, {'instagram': 'javascript:alert(1)'},
                        {'instagram': 'ftp://a.example/'}, {'stay_minutes': 0}, {'days_ahead': 9999}):
            self.assertEqual(self.client.post(reverse('manage_settings'), {**data, **changes}).status_code, 200, changes)
        self.assertEqual(self.client.post(reverse('manage_settings'), {**data, 'name': 'Nuovo nome'}).status_code, 302)
        self.assertContains(self.client.get('/'), 'Nuovo nome')

    def test_login_is_throttled(self):
        self.client.logout()
        for _ in range(5):
            self.client.post('/gestione/accesso/', {'username': 'staff', 'password': 'no'})
        self.assertFalse(AccessAlert.objects.exists())
        response = self.client.post('/gestione/accesso/', {'username': 'staff', 'password': 'pw-Test-12345'})
        self.assertEqual(response.status_code, 429)
        self.client.post('/admin/login/', {'username': 'staff', 'password': 'pw-Test-12345'})
        self.assertNotIn('_auth_user_id', self.client.session)
        self.assertEqual(AccessAlert.objects.count(), 1)
        # Da un altro indirizzo si entra, e si viene avvisati
        page = self.client.post('/gestione/accesso/', {'username': 'staff', 'password': 'pw-Test-12345'},
                                REMOTE_ADDR='203.0.113.5', follow=True)
        self.assertContains(page, 'Attenzione: più di 5 tentativi')
        self.assertContains(page, 'Tentativi di accesso sospetti')

    def test_typed_names_stay_out_of_the_log(self):
        self.client.logout()
        with self.assertLogs('accessi', 'WARNING') as log:
            for _ in range(6):
                self.client.post('/gestione/accesso/', {'username': 'PasswordScrittaQui!', 'password': 'no'})
        self.assertIn('127.0.0.1', log.output[0])
        self.assertNotIn('PasswordScrittaQui!', ''.join(log.output))

    def test_one_ipv6_network_counts_as_one_address(self):
        self.client.logout()
        for n in range(1, 6):  # sempre la stessa connessione, ogni volta con un indirizzo diverso
            self.client.post('/gestione/accesso/', {'username': 'staff', 'password': 'no'}, REMOTE_ADDR=f'2001:db8:0:1::{n}')
        for ip, status in (('2001:db8:0:1:aaaa::9', 429), ('2001:db8:0:2::1', 302)):
            page = self.client.post('/gestione/accesso/', {'username': 'staff', 'password': 'pw-Test-12345'}, REMOTE_ADDR=ip)
            self.assertEqual(page.status_code, status, ip)

    def test_address_used_for_the_limits(self):
        for ip, counted in (('203.0.113.5', '203.0.113.5'), ('::ffff:203.0.113.5', '203.0.113.5'),
                            ('2001:db8:0:1:2:3:4:5', '2001:db8:0:1::/64'), ('non-un-indirizzo', 'non-un-indirizzo'), ('', '')):
            self.assertEqual(accessi.client_ip(RequestFactory().get('/', REMOTE_ADDR=ip)), counted)

    @override_settings(EMAIL_HOST='posta.example.com', ALERT_EMAIL='titolare@example.com')
    def test_alert_by_email(self):
        self.client.logout()
        for _ in range(9):
            self.client.post('/gestione/accesso/', {'username': 'staff', 'password': 'no'})
        self.assertEqual([m.to for m in mail.outbox], [['titolare@example.com']])

    def test_nothing_public_reveals_the_back_office(self):
        self.client.logout()
        for url in ('/', '/menu/', '/prenota/', '/contatti/', '/recensioni/', '/privacy/', '/robots.txt', '/gestione/', '/x/'):
            text = self.client.get(url).content.decode()
            self.assertNotIn('gestione/', text, url)
            self.assertNotIn('admin', text, url)

    def test_production_needs_secret_addresses(self):
        code = ("import django; django.setup(); from django.urls import is_valid_path; "
                "print(*[bool(is_valid_path(p)) for p in ('/gestione/accesso/', '/admin/login/', '/retro-9f3k/accesso/', '/retro-9f3k/')])")
        env = {**os.environ, 'DJANGO_SETTINGS_MODULE': 'config.settings', 'DJANGO_DEBUG': '0', 'DJANGO_SECRET_KEY': 'x' * 60,
               'DJANGO_ALLOWED_HOSTS': 'testserver', 'GESTIONE_PATH': '', 'ADMIN_PATH': ''}

        def run():
            return subprocess.run([sys.executable, '-W', 'ignore', '-c', code], env=env, cwd=settings.BASE_DIR, capture_output=True, text=True)
        self.assertIn('GESTIONE_PATH', run().stderr)
        env.update(GESTIONE_PATH='retro-9f3k', DB_PATH=':memory:')
        done = run()
        self.assertEqual(done.stdout.strip(), 'False False True True', done.stderr[-500:])

    def test_passwords_are_stored_only_as_hashes(self):
        self.client.logout()
        self.client.post('/gestione/accesso/', {'username': 'staff', 'password': 'PasswordProvata!'})
        self.assertTrue(User.objects.get(username='staff').password.startswith('pbkdf2_sha256$'))
        dump = '\n'.join(connection.connection.iterdump())
        for secret in ('pw-Test-12345', 'PasswordProvata!'):
            self.assertNotIn(secret, dump)

    def test_right_passwords_are_not_errors(self):
        for _ in range(12):
            self.client.logout()
            self.client.post('/gestione/accesso/', {'username': 'staff', 'password': 'pw-Test-12345'})
            self.assertIn('_auth_user_id', self.client.session)
        self.assertFalse(FailedLogin.objects.exists())

    def test_admin_login_counts_too(self):
        self.client.logout()
        for _ in range(5):
            self.client.post('/admin/login/', {'username': 'staff', 'password': 'no'})
        self.assertEqual(self.client.post('/gestione/accesso/', {}).status_code, 429)

    def test_reviews_and_messages(self):
        review = Review.objects.create(name='A', rating=2, text='x')
        url = reverse('review_update', args=[review.pk])
        self.client.post(url, {'status': 'pubblicata'})
        self.client.post(url, {'reply': 'Ci dispiace'})
        self.assertContains(self.client.get('/recensioni/'), 'Ci dispiace')
        self.assertEqual(self.client.post(url, {'status': 'x'}).status_code, 400)
        message = Message.objects.create(name='A', contact='b', text='c')
        self.client.post(reverse('message_read', args=[message.pk]), {'read': '1'})
        self.assertTrue(Message.objects.get().read)

    def test_dashboard_numbers(self):
        for n, status in enumerate((Status.ARRIVED, Status.ARRIVED, Status.ARRIVED, Status.NO_SHOW)):
            self.make(date=NOW.date() - timedelta(days=n + 1), status=status)
        month = self.client.get('/gestione/').context['month']
        self.assertEqual((month['bookings'], month['covers'], month['no_show']), (4, 6, 25))


class CommandTests(Base):
    def test_initial_data_only_on_an_empty_database(self):
        with self.assertRaises(CommandError):
            call_command('dati_iniziali')
        OpeningHours.objects.all().delete()
        call_command('dati_iniziali', esempi=True, stdout=io.StringIO())
        for dish in Dish.objects.all():
            dish.full_clean()
        for booking in Booking.objects.all():
            booking.full_clean()
        Locale.load().full_clean()
        self.assertTrue(all('esempio' in review.text for review in Review.objects.all()))

    def test_old_data_becomes_anonymous(self):
        old = self.make(date=NOW.date() - timedelta(days=400), notes='x')
        recent = self.make()
        self.assertEqual(services.anonymize_old_data(), (1, 0))
        self.assertEqual(services.anonymize_old_data(), (0, 0))
        old.refresh_from_db()
        recent.refresh_from_db()
        self.assertEqual((old.phone, old.notes, recent.name), ('', '', 'Anna'))


class DemoTests(TestCase):
    def run_demo(self, path='forno-segreto-42', password='Lievito-Madre-7319', demo=True, **options):
        with override_settings(DEMO=demo, STAFF_PATH=path), mock.patch.dict(os.environ, {'STAFF_PASSWORD': password}):
            call_command('prepara_demo', stdout=io.StringIO(), **options)

    def test_ready_and_repeatable(self):
        self.run_demo(solo_controlli=True)
        self.assertFalse(User.objects.exists() or Category.objects.exists())
        self.run_demo()
        dishes, hashed = Dish.objects.count(), User.objects.get().password
        self.run_demo()
        user = User.objects.get()
        self.assertEqual((Dish.objects.count(), user.password), (dishes, hashed))
        self.assertTrue(user.is_staff and user.check_password('Lievito-Madre-7319'))
        self.assertFalse(user.is_superuser)
        self.assertTrue(Booking.objects.exists())
        self.run_demo(password='Farina-Forte-8842')
        self.assertTrue(User.objects.get().check_password('Farina-Forte-8842'))

    def test_refuses_weak_choices(self):
        for wrong in ({'path': 'gestione'}, {'path': 'recensioni'}, {'path': 'corto'}, {'path': 'con spazio 123'}, {'path': 'a/b/c/d/e/f'},
                      {'password': ''}, {'password': 'password'}, {'password': '1234567890'}, {'password': 'staff'}, {'demo': False}):
            with self.assertRaises(CommandError, msg=wrong):
                self.run_demo(**wrong)
        self.assertFalse(User.objects.exists())

    def test_lists_every_problem_without_showing_the_values(self):
        with self.assertRaises(CommandError) as caught:
            self.run_demo(path='il mio', password='zq7')
        text = str(caught.exception)
        for part in ('almeno 8 caratteri, ora sono 6', 'niente spazi', 'STAFF_PASSWORD: servono almeno 8 caratteri, ora sono 3'):
            self.assertIn(part, text)
        self.assertNotIn('il mio', text)
        self.assertNotIn('zq7', text)
