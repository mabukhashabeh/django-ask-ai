"""Groq provider — OpenAI-compatible endpoint."""

from __future__ import annotations

from .base import register_provider
from .openai import OpenAIProvider


class GroqProvider(OpenAIProvider):
    name = "groq"
    default_base_url = "https://api.groq.com/openai/v1"


register_provider("groq", GroqProvider)
