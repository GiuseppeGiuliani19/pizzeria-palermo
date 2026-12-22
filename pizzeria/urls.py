from django.contrib.auth.views import LogoutView
from django.urls import path

from . import views_manage as manage, views_public as public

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

    path('gestione/', manage.dashboard, name='dashboard'),
    path('gestione/accesso/', manage.Login.as_view(), name='manage_login'),
    path('gestione/uscita/', LogoutView.as_view(), name='manage_logout'),
    path('gestione/prenotazioni/', manage.bookings, name='manage_bookings'),
    path('gestione/prenotazioni/esporta.csv', manage.bookings_csv, name='manage_bookings_csv'),
    path('gestione/prenotazioni/nuova/', manage.booking_edit, name='booking_new'),
    path('gestione/prenotazioni/<int:pk>/', manage.booking_edit, name='booking_edit'),
    path('gestione/prenotazioni/<int:pk>/stato/', manage.booking_status, name='booking_status'),
    path('gestione/menu/', manage.menu, name='manage_menu'),
    path('gestione/menu/prezzi/', manage.prices, name='manage_prices'),
    path('gestione/menu/qr/', manage.qr, name='manage_qr'),
    path('gestione/categorie/nuova/', manage.category_edit, name='category_new'),
    path('gestione/categorie/<int:pk>/', manage.category_edit, name='category_edit'),
    path('gestione/piatti/nuovo/', manage.dish_edit, name='dish_new'),
    path('gestione/piatti/<int:pk>/', manage.dish_edit, name='dish_edit'),
    path('gestione/piatti/<int:pk>/disponibile/', manage.dish_toggle, name='dish_toggle'),
    path('gestione/recensioni/', manage.manage_reviews, name='manage_reviews'),
    path('gestione/recensioni/<int:pk>/', manage.review_update, name='review_update'),
    path('gestione/messaggi/', manage.manage_messages, name='manage_messages'),
    path('gestione/messaggi/<int:pk>/', manage.message_read, name='message_read'),
    path('gestione/impostazioni/', manage.settings_view, name='manage_settings'),
    path('gestione/orari/', manage.hours, name='manage_hours'),
    path('gestione/elimina/<str:kind>/<int:pk>/', manage.delete, name='manage_delete'),
]
