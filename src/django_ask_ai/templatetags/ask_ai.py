"""Template tags: {% ask_widget %} and {% ask_console %}.

Pure Django templates + vanilla JS, self-hosted assets, CSP-safe (no inline
event handlers), graceful no-JS fallback (plain form POST).
"""

from __future__ import annotations

from django import template
from django.middleware.csrf import get_token

register = template.Library()


def _base_context(context, greeting: str, compact: bool) -> dict:
    request = context.get("request")
    return {
        "greeting": greeting,
        "request": request,
        "compact": compact,
        "csrf_token": get_token(request) if request is not None else None,
    }


@register.inclusion_tag("django_ask_ai/widget.html", takes_context=True)
def ask_widget(context, greeting: str = "Ask a question about your data…"):
    return _base_context(context, greeting, compact=True)


@register.inclusion_tag("django_ask_ai/widget.html", takes_context=True)
def ask_console(context, greeting: str = "Ask your project anything you're allowed to see."):
    return _base_context(context, greeting, compact=False)
