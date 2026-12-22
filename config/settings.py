"""Impostazioni. In produzione si configurano solo con variabili d'ambiente (vedi README)."""
import os
from pathlib import Path

BASE_DIR = Path(__file__).resolve().parent.parent


def env_list(name, default=''):
    return [value.strip() for value in os.environ.get(name, default).split(',') if value.strip()]


DEBUG = os.environ.get('DJANGO_DEBUG', '1') == '1'
SECRET_KEY = os.environ.get('DJANGO_SECRET_KEY', 'chiave-solo-per-lo-sviluppo')
if not DEBUG and SECRET_KEY == 'chiave-solo-per-lo-sviluppo':
    raise RuntimeError('Con DJANGO_DEBUG=0 serve DJANGO_SECRET_KEY')
ALLOWED_HOSTS = env_list('DJANGO_ALLOWED_HOSTS', 'localhost,127.0.0.1')
RENDER_HOST = os.environ.get('RENDER_EXTERNAL_HOSTNAME', '')  # su Render il dominio arriva da solo
if RENDER_HOST:
    ALLOWED_HOSTS.append(RENDER_HOST)
# Sito dimostrativo: avviso su ogni pagina e niente motori di ricerca
DEMO = os.environ.get('DEMO', '0') == '1'

INSTALLED_APPS = [
    'django.contrib.admin',
    'django.contrib.auth',
    'django.contrib.contenttypes',
    'django.contrib.sessions',
    'django.contrib.messages',
    'django.contrib.staticfiles',
    'pizzeria',
]
MIDDLEWARE = [
    'django.middleware.security.SecurityMiddleware',
    'pizzeria.middleware.SecurityHeaders',
    'django.contrib.sessions.middleware.SessionMiddleware',
    'django.middleware.common.CommonMiddleware',
    'django.middleware.csrf.CsrfViewMiddleware',
    'django.contrib.auth.middleware.AuthenticationMiddleware',
    'django.contrib.messages.middleware.MessageMiddleware',
    'django.middleware.clickjacking.XFrameOptionsMiddleware',
]
if not DEBUG:  # durante lo sviluppo i file statici li serve già runserver
    MIDDLEWARE.insert(1, 'whitenoise.middleware.WhiteNoiseMiddleware')
    STORAGES = {
        'default': {'BACKEND': 'django.core.files.storage.FileSystemStorage'},
        'staticfiles': {'BACKEND': 'whitenoise.storage.CompressedManifestStaticFilesStorage'},
    }

ROOT_URLCONF = 'config.urls'
WSGI_APPLICATION = 'config.wsgi.application'
TEMPLATES = [{
    'BACKEND': 'django.template.backends.django.DjangoTemplates',
    'APP_DIRS': True,
    'OPTIONS': {'context_processors': [
        'django.template.context_processors.request',
        'django.contrib.auth.context_processors.auth',
        'django.contrib.messages.context_processors.messages',
        'pizzeria.context.site',
    ]},
}]

DATABASES = {'default': {
    'ENGINE': 'django.db.backends.sqlite3',
    'NAME': os.environ.get('DB_PATH', BASE_DIR / 'db.sqlite3'),
    'OPTIONS': {
        # Le scritture si mettono in fila: due prenotazioni non possono prendere lo stesso posto
        'transaction_mode': 'IMMEDIATE',
        'timeout': 20,
        'init_command': 'PRAGMA journal_mode=WAL; PRAGMA synchronous=NORMAL;',
    },
}}
DEFAULT_AUTO_FIELD = 'django.db.models.BigAutoField'
AUTH_PASSWORD_VALIDATORS = [{'NAME': f'django.contrib.auth.password_validation.{name}'} for name in (
    'UserAttributeSimilarityValidator', 'MinimumLengthValidator', 'CommonPasswordValidator', 'NumericPasswordValidator')]

LANGUAGE_CODE = 'it'
TIME_ZONE = 'Europe/Rome'
USE_I18N = USE_TZ = True

STATIC_URL = 'static/'
STATIC_ROOT = BASE_DIR / 'staticfiles'

AUTHENTICATION_BACKENDS = ['pizzeria.accessi.ThrottledLogin', 'django.contrib.auth.backends.ModelBackend']
LOGIN_URL = 'manage_login'
LOGIN_REDIRECT_URL = 'dashboard'
LOGOUT_REDIRECT_URL = 'home'
SESSION_COOKIE_AGE = 60 * 60 * 12

# Dietro un proxy (nginx, Render, ...) l'indirizzo del visitatore arriva in X-Forwarded-For
BEHIND_PROXY = os.environ.get('BEHIND_PROXY', '0') == '1'
# Se il proxy scrive l'indirizzo in un'intestazione sua, che il visitatore non può falsificare (Cloudflare: CF-Connecting-IP)
CLIENT_IP_HEADER = 'HTTP_' + os.environ.get('CLIENT_IP_HEADER', '').strip().upper().replace('-', '_')
# Con HTTPS, per esempio DJANGO_CSRF_ORIGINS=https://pizzeria.it
CSRF_TRUSTED_ORIGINS = env_list('DJANGO_CSRF_ORIGINS')
if RENDER_HOST:
    CSRF_TRUSTED_ORIGINS.append(f'https://{RENDER_HOST}')
if CSRF_TRUSTED_ORIGINS:
    SESSION_COOKIE_SECURE = CSRF_COOKIE_SECURE = True
    SECURE_HSTS_SECONDS = 60 * 60 * 24 * 30
    if BEHIND_PROXY:
        SECURE_PROXY_SSL_HEADER = ('HTTP_X_FORWARDED_PROTO', 'https')

# Email di conferma: facoltative, partono solo se EMAIL_HOST è impostato
EMAIL_HOST = os.environ.get('EMAIL_HOST', '')
EMAIL_PORT = int(os.environ.get('EMAIL_PORT', '587'))
EMAIL_HOST_USER = os.environ.get('EMAIL_USER', '')
EMAIL_HOST_PASSWORD = os.environ.get('EMAIL_PASSWORD', '')
EMAIL_USE_TLS = EMAIL_PORT == 587
EMAIL_USE_SSL = EMAIL_PORT == 465
EMAIL_TIMEOUT = 8
DEFAULT_FROM_EMAIL = os.environ.get('EMAIL_FROM', EMAIL_HOST_USER or 'webmaster@localhost')

# Indirizzi segreti del gestionale e degli account: li sceglie chi pubblica il sito
STAFF_PATH = os.environ.get('GESTIONE_PATH', 'gestione' if DEBUG else '').strip(' /')
if not STAFF_PATH:
    raise RuntimeError('Con DJANGO_DEBUG=0 serve GESTIONE_PATH: un indirizzo difficile da indovinare per il gestionale')
ADMIN_PATH = os.environ.get('ADMIN_PATH', 'admin' if DEBUG else '').strip('/')
# Chi riceve per email gli avvisi sui tentativi di accesso
ALERT_EMAIL = os.environ.get('ALERT_EMAIL', '')

os.umask(0o077)  # database e file creati dal sito leggibili solo dal suo utente
