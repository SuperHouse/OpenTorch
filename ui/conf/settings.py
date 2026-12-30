"""
Django settings for the OpenTorch UI (opentorch-ui).

The UI is a satellite of Register, built like testomatic-ui. Settings that the supervisor
needs to run safely (serial port, SV cap, heartbeat timeout) are not here: they are in the
supervisor's own configuration, so the supervisor does not depend on the UI.

https://docs.djangoproject.com/en/5.2/topics/settings/
"""

import os
import sys

from pathlib import Path

from django.contrib.messages import constants as messages

from dotenv import load_dotenv

BASE_DIR = Path(__file__).resolve().parent.parent

# Take environment variables from ui/.env, or from $OPENTORCH_ENV_FILE (on the Pi:
# /var/lib/opentorch/ui.env, on the data partition; see deploy/README.md). Variables that are
# already set in the environment are not changed.
load_dotenv(os.environ.get('OPENTORCH_ENV_FILE') or BASE_DIR / '.env')

SECRET_KEY = os.environ.get('SECRET_KEY')

DEBUG = os.environ.get('DEBUG', 'True') in (True, 'True', 'true', '1')

ALLOWED_HOSTS = [h.strip() for h in os.environ.get('ALLOWED_HOSTS', '').split(',') if h.strip()]

# The Register instance this oven talks to, e.g. "https://register.example.com" (no trailing
# slash), and the oven's API key from Register's Oven page. Used by register_satellite.
REGISTER_API_URL = os.environ.get('REGISTER_API_URL', '')
REGISTER_API_KEY = os.environ.get('REGISTER_API_KEY', '')

# The supervisor (opentorchd). The UI talks to it only through controller/oven/client.py, which
# uses only the standard library. OPENTORCH_SOCKET empty: the client's default
# (/run/opentorch/supervisor.sock on the Pi, ~/.opentorch/supervisor.sock on a Mac).
CONTROLLER_DIR = BASE_DIR.parent / 'controller'
if str(CONTROLLER_DIR) not in sys.path:
    sys.path.insert(0, str(CONTROLLER_DIR))
OPENTORCH_SOCKET = os.environ.get('OPENTORCH_SOCKET', '')
# The on-screen keyboard (static/js/keyboard.js): 'kiosk' = only for a browser on this computer
# (the touchscreen; Chromium in kiosk mode has no keyboard of its own), 'always' (to try it on
# a Mac), or 'never'.
OPENTORCH_KEYBOARD = os.environ.get('OPENTORCH_KEYBOARD', 'kiosk')
# Uploads to Register (sessions, probe passes, saved drafts). Set it to off on a test device,
# so that nothing from it reaches the live Register; profile sync and login still work.
OPENTORCH_UPLOADS = os.environ.get('OPENTORCH_UPLOADS', 'on').lower() not in ('off', 'false', '0', 'no')
# Where opentorchd writes the session logs, for the chart history (its default: controller/logs).
OPENTORCH_LOG_DIR = Path(os.environ.get('OPENTORCH_LOG_DIR', '') or CONTROLLER_DIR / 'logs')

# Application definition

INSTALLED_APPS = [
    'django.contrib.admin',
    'django.contrib.auth',
    'django.contrib.contenttypes',
    'django.contrib.sessions',
    'django.contrib.messages',
    'register_satellite',
    'core',
    'profiles',
    'operator_view',
    'oven_sessions',
    'tuning',
    'django.contrib.staticfiles',
]

MIDDLEWARE = [
    'django.middleware.security.SecurityMiddleware',
    'django.contrib.sessions.middleware.SessionMiddleware',
    'django.middleware.common.CommonMiddleware',
    'django.middleware.csrf.CsrfViewMiddleware',
    'django.contrib.auth.middleware.AuthenticationMiddleware',
    'django.contrib.messages.middleware.MessageMiddleware',
    'django.middleware.clickjacking.XFrameOptionsMiddleware',
]

ROOT_URLCONF = 'conf.urls'

TEMPLATES = [
    {
        'BACKEND': 'django.template.backends.django.DjangoTemplates',
        'DIRS': [],
        'APP_DIRS': True,
        'OPTIONS': {
            'context_processors': [
                'django.template.context_processors.debug',
                'django.template.context_processors.request',
                'django.contrib.auth.context_processors.auth',
                'django.contrib.messages.context_processors.messages',
                'core.context_processors.project_version',
                'core.context_processors.theme',
                'core.context_processors.keyboard',
                'core.context_processors.op_bar',
                'register_satellite.context_processors.operator_avatar',
            ],
        },
    },
]

WSGI_APPLICATION = 'conf.wsgi.application'
ASGI_APPLICATION = 'conf.asgi.application'


# Database

DATABASES = {
    'default': {
        'ENGINE': 'django.db.backends.sqlite3',
        # On the Pi the database is on the data partition (OPENTORCH_DB in ui.env), because the
        # root filesystem is read only.
        'NAME': os.environ.get('OPENTORCH_DB') or BASE_DIR / 'db.sqlite3',
    }
}


# Password validation

AUTH_PASSWORD_VALIDATORS = [
    {
        'NAME': 'django.contrib.auth.password_validation.UserAttributeSimilarityValidator',
    },
    {
        'NAME': 'django.contrib.auth.password_validation.MinimumLengthValidator',
    },
    {
        'NAME': 'django.contrib.auth.password_validation.CommonPasswordValidator',
    },
    {
        'NAME': 'django.contrib.auth.password_validation.NumericPasswordValidator',
    },
]

LOGIN_URL = '/accounts/login/'
LOGIN_REDIRECT_URL = '/'
LOGOUT_REDIRECT_URL = '/'

# Operators log in with their Register accounts. RegisterAuthBackend falls back to the cached
# password hash when Register cannot be reached or has an error (5xx). LocalAccountBackend keeps
# local-only accounts (for example a break-glass admin made with createsuperuser) working without
# Register. Do not use Django's ModelBackend here: it accepts an operator's cached password after
# Register has rejected the login.
AUTHENTICATION_BACKENDS = [
    'register_satellite.auth_backends.RegisterAuthBackend',
    'register_satellite.auth_backends.LocalAccountBackend',
]

# No automatic logout (decided 2026-12-15): the oven is in a secure production area, so a login
# lasts until someone logs out or another person logs in. One year is "never" in practice.
SESSION_COOKIE_AGE = 365 * 24 * 60 * 60

# Internationalization

LANGUAGE_CODE = 'en-AU'

TIME_ZONE = 'Australia/Melbourne'

USE_I18N = False

USE_TZ = True

DATE_FORMAT = 'j-N-Y'

MESSAGE_TAGS = {
    messages.DEBUG: 'alert-secondary',
    messages.INFO: 'alert-info',
    messages.SUCCESS: 'alert-success',
    messages.WARNING: 'alert-warning',
    messages.ERROR: 'alert-danger',
}

# Static files (CSS, JavaScript, images, and the vendor files in static/vendor: no CDN, so the
# oven's screen works without the internet)

STATIC_URL = 'static/'
STATICFILES_DIRS = [
    BASE_DIR / 'static',
]
STATIC_ROOT = BASE_DIR / 'staticfiles'

DEFAULT_AUTO_FIELD = 'django.db.models.BigAutoField'

# Everything at WARNING and above goes to stderr, also with DEBUG off, so that systemd's journal
# has it (`journalctl -u opentorch-ui`). Django's own default shows nothing with DEBUG off.
LOGGING = {
    'version': 1,
    'disable_existing_loggers': False,
    'handlers': {
        'console': {'class': 'logging.StreamHandler'},
    },
    'root': {'handlers': ['console'], 'level': 'WARNING'},
    'loggers': {
        'django': {'handlers': ['console'], 'level': 'WARNING', 'propagate': False},
    },
}

# Keeps the tests away from a real opentorchd (see core/test_runner.py).
TEST_RUNNER = 'core.test_runner.SafeRunner'
