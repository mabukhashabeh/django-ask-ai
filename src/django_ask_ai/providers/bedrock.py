"""AWS Bedrock provider — requires the [bedrock] extra (boto3 for SigV4)."""

from __future__ import annotations

from typing import Any

from ..exceptions import AskProviderError, AskTimeout
from .base import BaseProvider, ProviderResponse, register_provider


class BedrockProvider(BaseProvider):
    name = "bedrock"
    supports_json_mode = False

    def complete(
        self,
        *,
        system: str,
        user: str,
        json_schema: dict[str, Any] | None = None,
        timeout_s: float = 20.0,
        max_tokens: int = 1024,
    ) -> ProviderResponse:
        try:
            import boto3
            from botocore.config import Config
            from botocore.exceptions import BotoCoreError, ClientError
        except ImportError as exc:
            raise AskProviderError(
                'Bedrock requires the extra: pip install "django-ask-ai[bedrock]".'
            ) from exc

        region = self.options.get("region", "us-east-1")
        client = boto3.client(
            "bedrock-runtime",
            region_name=region,
            config=Config(read_timeout=timeout_s, connect_timeout=5),
        )
        try:
            response = client.converse(
                modelId=self.model,
                system=[{"text": system}] if system else [],
                messages=[{"role": "user", "content": [{"text": user}]}],
                inferenceConfig={"maxTokens": max_tokens},
            )
        except ClientError as exc:
            raise AskProviderError(f"Bedrock error: {exc}") from exc
        except BotoCoreError as exc:
            if "timed out" in str(exc).lower():
                raise AskTimeout(f"Bedrock timed out after {timeout_s}s.") from exc
            raise AskProviderError(f"Bedrock error: {exc}") from exc

        blocks = response.get("output", {}).get("message", {}).get("content", [])
        text = "".join(b.get("text", "") for b in blocks)
        usage = response.get("usage", {})
        return ProviderResponse(
            text=text,
            tokens_in=int(usage.get("inputTokens", 0) or 0),
            tokens_out=int(usage.get("outputTokens", 0) or 0),
            model=self.model,
            raw={"usage": usage},
        )


register_provider("bedrock", BedrockProvider)
