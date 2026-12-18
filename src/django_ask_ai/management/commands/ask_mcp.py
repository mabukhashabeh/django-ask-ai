"""manage.py ask_mcp — serve the ``ask`` tool over MCP (stdio) as one Django user.

    python manage.py ask_mcp --username alice

Every question runs with alice's Groups (scope) and Django permissions and is
audited under her account with surface="mcp". The MCP client cannot change
the user or scope. ``--agent-profile <name>`` narrows the tool further to an
ASK_AI["AGENT_PROFILES"] entry (it can only remove access).
"""

from __future__ import annotations

from typing import Any

from django.contrib.auth import get_user_model
from django.core.management.base import BaseCommand, CommandError


class Command(BaseCommand):
    help = "Serve the ask tool over MCP (stdio) on behalf of one Django user."

    def add_arguments(self, parser: Any) -> None:
        parser.add_argument(
            "--username",
            required=True,
            help="Django user the tool acts as (their scope and permissions apply).",
        )
        parser.add_argument(
            "--agent-profile",
            default=None,
            help='ASK_AI["AGENT_PROFILES"] entry that narrows what the tool may read.',
        )

    def handle(self, *args: Any, **options: Any) -> None:
        user = self._load_user(options["username"])
        from django_ask_ai.exceptions import AskConfigError
        from django_ask_ai.surfaces.mcp import build_server

        extra = {"agent_profile": options["agent_profile"]} if options["agent_profile"] else {}
        try:
            server = build_server(user, **extra)
        except (ImportError, AskConfigError) as exc:
            raise CommandError(str(exc)) from exc
        server.run("stdio")

    @staticmethod
    def _load_user(username: str) -> Any:
        model = get_user_model()
        try:
            user = model._default_manager.get_by_natural_key(username)
        except model.DoesNotExist as exc:
            raise CommandError(f"No user named {username!r}.") from exc
        if not user.is_active:
            raise CommandError(f"User {username!r} is inactive.")
        return user
