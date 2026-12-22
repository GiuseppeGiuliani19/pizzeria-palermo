from django.conf import settings
from django.contrib.auth.views import LogoutView
from django.urls import include, path

from . import views_manage as manage, views_public as public

staff = [
    path('', manage.dashboard, name='dashboard'),
    path('accesso/', manage.Login.as_view(), name='manage_login'),
    path('uscita/', LogoutView.as_view(), name='manage_logout'),
    path('prenotazioni/', manage.bookings, name='manage_bookings'),
    path('prenotazioni/esporta.csv', manage.bookings_csv, name='manage_bookings_csv'),
    path('prenotazioni/nuova/', manage.booking_edit, name='booking_new'),
    path('prenotazioni/<int:pk>/', manage.booking_edit, name='booking_edit'),
    path('prenotazioni/<int:pk>/stato/', manage.booking_status, name='booking_status'),
    path('menu/', manage.menu, name='manage_menu'),
    path('menu/prezzi/', manage.prices, name='manage_prices'),
    path('menu/qr/', manage.qr, name='manage_qr'),
    path('categorie/nuova/', manage.category_edit, name='category_new'),
    path('categorie/<int:pk>/', manage.category_edit, name='category_edit'),
    path('piatti/nuovo/', manage.dish_edit, name='dish_new'),
    path('piatti/<int:pk>/', manage.dish_edit, name='dish_edit'),
    path('piatti/<int:pk>/disponibile/', manage.dish_toggle, name='dish_toggle'),
    path('recensioni/', manage.manage_reviews, name='manage_reviews'),
    path('recensioni/<int:pk>/', manage.review_update, name='review_update'),
    path('messaggi/', manage.manage_messages, name='manage_messages'),
    path('messaggi/<int:pk>/', manage.message_read, name='message_read'),
    path('impostazioni/', manage.settings_view, name='manage_settings'),
    path('orari/', manage.hours, name='manage_hours'),
    path('elimina/<str:kind>/<int:pk>/', manage.delete, name='manage_delete'),
]

urlpatterns = [
    path('', public.home, name='home'),
    path('menu/', public.menu, name='menu'),
    path('prenota/', public.book, name='book'),
    path('prenotazione/', public.booking_lookup, name='booking_lookup'),
    path('prenotazione/<str:token>/', public.booking_detail, name='booking_detail'),
    path('prenotazione/<str:token>/annulla/', public.booking_cancel, name='booking_cancel'),
    path('prenotazione/<str:token>/calendario.ics', public.booking_calendar, name='booking_calendar'),
    path('recensioni/', public.reviews, name='reviews'),
    path('contatti/', public.contacts, name='contacts'),
    path('privacy/', public.privacy, name='privacy'),
    path('robots.txt', public.robots, name='robots'),

    path(f'{settings.STAFF_PATH}/', include(staff)),
]
