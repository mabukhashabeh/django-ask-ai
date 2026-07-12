"""Demo settings for the django-ask-ai example project.

Run it:

    cd example_project
    python manage.py migrate
    python manage.py seed_demo
    python manage.py ask_ai "how many orders were paid this month?"
    python manage.py runserver   # then open /console/ as demo users

Default backend is a local Ollama instance (free, offline). Set
ASK_AI_PROVIDER / ASK_AI_MODEL / ASK_AI_API_KEY env vars to use a cloud
provider instead.
"""

import os
from pathlib import Path

BASE_DIR = Path(__file__).resolve().parent.parent

SECRET_KEY = "demo-insecure-key-do-not-deploy"
DEBUG = True
ALLOWED_HOSTS = ["*"]

INSTALLED_APPS = [
    "django.contrib.admin",
    "django.contrib.auth",
    "django.contrib.contenttypes",
    "django.contrib.sessions",
    "django.contrib.messages",
    "django.contrib.staticfiles",
    "rest_framework",
    "django_ask_ai",
    "shop",
]

MIDDLEWARE = [
    "django.middleware.security.SecurityMiddleware",
    "django.contrib.sessions.middleware.SessionMiddleware",
    "django.middleware.common.CommonMiddleware",
    "django.middleware.csrf.CsrfViewMiddleware",
    "django.contrib.auth.middleware.AuthenticationMiddleware",
    "django.contrib.messages.middleware.MessageMiddleware",
    "django.middleware.clickjacking.XFrameOptionsMiddleware",
]

ROOT_URLCONF = "demo.urls"

TEMPLATES = [
    {
        "BACKEND": "django.template.backends.django.DjangoTemplates",
        "DIRS": [BASE_DIR / "templates"],
        "APP_DIRS": True,
        "OPTIONS": {
            "context_processors": [
                "django.template.context_processors.debug",
                "django.template.context_processors.request",
                "django.contrib.auth.context_processors.auth",
                "django.contrib.messages.context_processors.messages",
            ]
        },
    }
]

DATABASES = {
    "default": {
        "ENGINE": "django.db.backends.sqlite3",
        "NAME": BASE_DIR / "db.sqlite3",
    }
}

STATIC_URL = "static/"
DEFAULT_AUTO_FIELD = "django.db.models.BigAutoField"
USE_TZ = True

LOGIN_REDIRECT_URL = "/console/"
LOGIN_URL = "/accounts/login/"

# -- django-ask-ai -----------------------------------------------------------

ASK_AI = {
    "BACKENDS": {
        "default": {
            "PROVIDER": os.environ.get("ASK_AI_PROVIDER", "ollama"),
            "MODEL": os.environ.get("ASK_AI_MODEL", "llama3.1"),
            "API_KEY": os.environ.get("ASK_AI_API_KEY"),
            "BASE_URL": os.environ.get(
                "ASK_AI_BASE_URL",
                "http://localhost:11434" if not os.environ.get("ASK_AI_PROVIDER") else None,
            ),
        },
    },
    "SCOPES": {
        # superusers / developers: everything, incl. display-only code answers
        "default": {"schema": "__all__", "data": "full", "code_answers": True},
        # support team: orders + shipping, but no customer contact details
        "support": {
            "schema": ["shop.Order", "shop.Shipment", "shop.Customer", "shop.Product"],
            "exclude": ["customer__email", "customer__phone"],
            "description": "Order and shipping questions, no contact details.",
        },
        # managers: whole shop, aggregates only (no row-level data)
        "managers": {
            "schema": ["shop"],
            "data": "aggregates_only",
            "description": "Business metrics over the whole shop.",
        },
        # end customers: only their own orders
        "customers": {
            "schema": ["shop.Order", "shop.Shipment"],
            "row_filter": "shop.scopes.own_orders_only",
            "description": "Your own orders and deliveries.",
        },
    },
    "CONTEXT_DOCS": [str(BASE_DIR / "docs" / "business.md")],
    # Optional: point at a host MCP gateway for Jira/Confluence (read-only tools).
    # LocalDocs is auto-wired from CONTEXT_DOCS for knowledge/decision intents.
    # "CONTEXT_PROVIDERS": [
    #     {
    #         "PROVIDER": "django_ask_ai.context.providers.mcp.McpContextProvider",
    #         "OPTIONS": {
    #             "url": os.environ.get("ASK_AI_MCP_URL", ""),
    #             "tool": "jira_search",
    #             "allowed_tools": ["jira_search", "confluence_search"],
    #             "name": "jira",
    #         },
    #     },
    # ],
    "MAX_ROWS": 50,
    "CACHE_AGGREGATES_S": 120,
}
