"""Together AI provider — OpenAI-compatible endpoint."""

from __future__ import annotations

from .base import register_provider
from .openai import OpenAIProvider


class TogetherProvider(OpenAIProvider):
    name = "together"
    default_base_url = "https://api.together.xyz/v1"


register_provider("together", TogetherProvider)
