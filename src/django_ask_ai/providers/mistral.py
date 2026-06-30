"""Mistral provider — OpenAI-compatible endpoint."""

from __future__ import annotations

from .base import register_provider
from .openai import OpenAIProvider


class MistralProvider(OpenAIProvider):
    name = "mistral"
    default_base_url = "https://api.mistral.ai/v1"


register_provider("mistral", MistralProvider)
