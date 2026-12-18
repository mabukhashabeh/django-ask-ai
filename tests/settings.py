"""Test settings."""

import os

BASE_DIR = os.path.dirname(os.path.abspath(__file__))

SECRET_KEY = "test-only-secret-key"
DEBUG = True
USE_TZ = True
ALLOWED_HOSTS = ["*"]

if os.environ.get("ASK_AI_TEST_DB") == "postgres":
    DATABASES = {
        "default": {
            "ENGINE": "django.db.backends.postgresql",
            "NAME": os.environ.get("POSTGRES_DB", "askai"),
            "USER": os.environ.get("POSTGRES_USER", "postgres"),
            "PASSWORD": os.environ.get("POSTGRES_PASSWORD", "postgres"),
            "HOST": os.environ.get("POSTGRES_HOST", "localhost"),
            "PORT": os.environ.get("POSTGRES_PORT", "5432"),
        }
    }
else:
    DATABASES = {
        "default": {
            "ENGINE": "django.db.backends.sqlite3",
            "NAME": ":memory:",
        }
    }

INSTALLED_APPS = [
    "django.contrib.admin",
    "django.contrib.auth",
    "django.contrib.contenttypes",
    "django.contrib.sessions",
    "django.contrib.messages",
    "django.contrib.staticfiles",
    "rest_framework",
    "django_ask_ai",
    "tests.testapp",
]

MIDDLEWARE = [
    "django.contrib.sessions.middleware.SessionMiddleware",
    "django.middleware.common.CommonMiddleware",
    "django.middleware.csrf.CsrfViewMiddleware",
    "django.contrib.auth.middleware.AuthenticationMiddleware",
    "django.contrib.messages.middleware.MessageMiddleware",
]

TEMPLATES = [
    {
        "BACKEND": "django.template.backends.django.DjangoTemplates",
        "DIRS": [],
        "APP_DIRS": True,
        "OPTIONS": {
            "context_processors": [
                "django.template.context_processors.request",
                "django.contrib.auth.context_processors.auth",
                "django.contrib.messages.context_processors.messages",
            ]
        },
    }
]

# django-guardian is optional: its adapter test runs only when it is installed
try:
    import guardian  # noqa: F401
except ImportError:
    pass
else:
    INSTALLED_APPS.append("guardian")
    ANONYMOUS_USER_NAME = None  # no guardian anonymous user row in tests

ROOT_URLCONF = "tests.urls"
STATIC_URL = "/static/"
DEFAULT_AUTO_FIELD = "django.db.models.BigAutoField"

ASK_AI = {
    "BACKENDS": {
        "default": {"PROVIDER": "deterministic", "MODEL": "deterministic"},
    },
    "SCOPES": {
        "default": {"schema": "__all__", "data": "full", "code_answers": True},
        "support": {
            "schema": ["testapp.Order", "testapp.Shipment", "testapp.Customer"],
            "data": "full",
            "exclude": ["customer__phone", "customer__email"],
        },
        "onboarding": {"schema": "__all__", "data": "aggregates_only"},
        "customer": {
            "schema": ["testapp.Order"],
            "row_filter": "tests.testapp.scopes.own_orders",
        },
    },
    "CACHE_AGGREGATES_S": 0,  # individual tests opt in
}

REST_FRAMEWORK = {
    "DEFAULT_AUTHENTICATION_CLASSES": [
        "rest_framework.authentication.SessionAuthentication",
    ],
}
