"""
Django settings for the OpenTorch UI (opentorch-ui).

The UI is a satellite of Register, built like testomatic-ui. Settings that the supervisor
needs to run safely (serial port, SV cap, heartbeat timeout) are not here: they are in the
supervisor's own configuration, so the supervisor does not depend on the UI.

https://docs.djangoproject.com/en/5.2/topics/settings/
"""

import os

from pathlib import Path

from django.contrib.messages import constants as messages

from dotenv import load_dotenv

BASE_DIR = Path(__file__).resolve().parent.parent

load_dotenv(BASE_DIR / '.env')  # take environment variables from ui/.env

SECRET_KEY = os.environ.get('SECRET_KEY')

DEBUG = os.environ.get('DEBUG', 'True') in (True, 'True', 'true', '1')

ALLOWED_HOSTS = [h.strip() for h in os.environ.get('ALLOWED_HOSTS', '').split(',') if h.strip()]

# The Register instance this oven talks to, e.g. "https://register.example.com" (no trailing
# slash), and the oven's API key from Register's Oven page. Used by register_satellite.
REGISTER_API_URL = os.environ.get('REGISTER_API_URL', '')
REGISTER_API_KEY = os.environ.get('REGISTER_API_KEY', '')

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
        'NAME': BASE_DIR / 'db.sqlite3',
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
# password hash when Register cannot be reached. ModelBackend keeps local-only accounts (for
# example a break-glass admin made with createsuperuser) working without Register.
AUTHENTICATION_BACKENDS = [
    'register_satellite.auth_backends.RegisterAuthBackend',
    'django.contrib.auth.backends.ModelBackend',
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
