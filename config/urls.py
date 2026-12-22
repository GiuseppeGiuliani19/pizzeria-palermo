from django.conf import settings
from django.contrib import admin
from django.urls import include, path

urlpatterns = [
    path('', include('pizzeria.urls')),
]
if settings.ADMIN_PATH:
    urlpatterns.insert(0, path(f'{settings.ADMIN_PATH}/', admin.site.urls))
