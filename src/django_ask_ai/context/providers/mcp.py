"""Generic MCP / HTTP JSON-RPC knowledge provider (Jira, Confluence, …).

Host configures URL + tool + allowed_tools. The package never hardcodes
Atlassian. Write tools are rejected by ``allowed_tools``.
"""

from __future__ import annotations

import json
import logging
import urllib.error
import urllib.request
from typing import Any

from .base import ContextSnippet

logger = logging.getLogger(__name__)

_WRITE_MARKERS = (
    "create",
    "update",
    "delete",
    "transition",
    "write",
    "edit",
    "add_comment",
    "upload",
)


class McpContextProvider:
    """Call a host MCP/gateway tool and normalize snippets."""

    name = "mcp"

    def __init__(
        self,
        *,
        url: str = "",
        tool: str = "search",
        headers: dict[str, str] | None = None,
        timeout_s: float = 8.0,
        max_snippets: int = 3,
        allowed_tools: list[str] | None = None,
        name: str | None = None,
    ) -> None:
        self.url = (url or "").strip()
        self.tool = (tool or "search").strip()
        self.headers = dict(headers or {})
        self.timeout_s = float(timeout_s)
        self.max_snippets = int(max_snippets)
        self.allowed_tools = [str(t) for t in (allowed_tools or [self.tool])]
        if name:
            self.name = name

    def supports(self, intent: str) -> bool:
        return intent in {"knowledge", "decision"} and bool(self.url)

    def search(
        self,
        question: str,
        *,
        scope: str,
        intent: str,
        limit: int = 5,
    ) -> list[ContextSnippet]:
        if not self.url:
            return []
        if not self._tool_allowed(self.tool):
            logger.warning("MCP tool %r blocked by allowed_tools", self.tool)
            return []
        try:
            raw = self._call_tool(question, limit=min(limit, self.max_snippets))
        except Exception:  # noqa: BLE001
            logger.exception("MCP call failed for tool %s", self.tool)
            return []
        return self._normalize(raw)[: min(limit, self.max_snippets)]

    def _tool_allowed(self, tool: str) -> bool:
        t = tool.lower()
        if any(m in t for m in _WRITE_MARKERS):
            return False
        allowed = {a.lower() for a in self.allowed_tools}
        return t in allowed or tool in self.allowed_tools

    def _call_tool(self, question: str, *, limit: int) -> Any:
        payload = {
            "jsonrpc": "2.0",
            "id": 1,
            "method": "tools/call",
            "params": {
                "name": self.tool,
                "arguments": {"query": question, "q": question, "limit": limit},
            },
        }
        data = json.dumps(payload).encode("utf-8")
        req = urllib.request.Request(
            self.url,
            data=data,
            headers={"Content-Type": "application/json", **self.headers},
            method="POST",
        )
        with urllib.request.urlopen(req, timeout=self.timeout_s) as resp:  # noqa: S310
            body = json.loads(resp.read().decode("utf-8"))
        if isinstance(body, dict) and body.get("error"):
            raise RuntimeError(str(body["error"]))
        result = body.get("result") if isinstance(body, dict) else body
        if isinstance(result, dict) and "content" in result:
            texts = []
            for block in result.get("content") or []:
                if isinstance(block, dict) and block.get("text"):
                    texts.append(block["text"])
            if texts:
                try:
                    return json.loads(texts[0])
                except Exception:  # noqa: BLE001
                    return [{"title": self.tool, "excerpt": texts[0][:800]}]
        return result

    def _normalize(self, raw: Any) -> list[ContextSnippet]:
        items: list[Any]
        if isinstance(raw, list):
            items = raw
        elif isinstance(raw, dict):
            for key in ("results", "issues", "pages", "items", "data"):
                if isinstance(raw.get(key), list):
                    items = raw[key]
                    break
            else:
                items = [raw]
        else:
            return []
        out: list[ContextSnippet] = []
        for i, item in enumerate(items):
            if not isinstance(item, dict):
                continue
            title = str(
                item.get("title")
                or item.get("key")
                or item.get("summary")
                or item.get("name")
                or f"result-{i+1}"
            )
            excerpt = str(
                item.get("excerpt")
                or item.get("text")
                or item.get("description")
                or item.get("body")
                or ""
            )[:800]
            url = str(item.get("url") or item.get("link") or item.get("webUrl") or "")
            out.append(
                ContextSnippet(
                    title=title,
                    excerpt=excerpt,
                    source=self.name,
                    url=url,
                    score=float(len(items) - i),
                )
            )
        return out
