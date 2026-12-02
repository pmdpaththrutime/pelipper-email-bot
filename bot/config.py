"""Route configuration (routes.toml) and environment lookups."""

from __future__ import annotations

import os
import tomllib
from dataclasses import dataclass
from pathlib import Path


class ConfigError(Exception):
    """Raised for missing/invalid configuration. Messages never contain secret values."""


def require_env(name: str) -> str:
    value = os.environ.get(name, "").strip()
    if not value:
        raise ConfigError(f"Environment variable {name} is not set")
    return value


@dataclass(frozen=True)
class Route:
    """One Gmail search -> one Discord webhook.

    Secrets are never stored here, only the *names* of the env vars that hold them:
    - Discord webhook URL: the env var named by ``webhook_env``
    - Gmail OAuth credentials: ``GMAIL_<ACCOUNT>_CLIENT_ID`` / ``_CLIENT_SECRET`` / ``_REFRESH_TOKEN``
    """

    name: str
    account: str
    query: str
    webhook_env: str
    mention_role_id: str | None = None

    @property
    def webhook_url(self) -> str:
        return require_env(self.webhook_env)

    def gmail_credentials(self) -> tuple[str, str, str]:
        prefix = "GMAIL_" + self.account.upper().replace("-", "_")
        return (
            require_env(f"{prefix}_CLIENT_ID"),
            require_env(f"{prefix}_CLIENT_SECRET"),
            require_env(f"{prefix}_REFRESH_TOKEN"),
        )


def load_routes(path: Path) -> list[Route]:
    try:
        data = tomllib.loads(path.read_text(encoding="utf-8"))
    except FileNotFoundError:
        raise ConfigError(f"Routes file not found: {path}") from None
    except tomllib.TOMLDecodeError as exc:
        raise ConfigError(f"Invalid TOML in {path}: {exc}") from None

    entries = data.get("routes")
    if not entries:
        raise ConfigError(f"{path} defines no [[routes]]")

    routes: list[Route] = []
    seen: set[str] = set()
    for i, entry in enumerate(entries, start=1):
        missing = [key for key in ("name", "account", "query", "webhook_env") if not entry.get(key)]
        if missing:
            raise ConfigError(f"Route #{i} in {path} is missing: {', '.join(missing)}")
        route = Route(
            name=entry["name"],
            account=entry["account"],
            query=entry["query"],
            webhook_env=entry["webhook_env"],
            mention_role_id=str(entry["mention_role_id"]) if entry.get("mention_role_id") else None,
        )
        if route.name in seen:
            raise ConfigError(f"Duplicate route name: {route.name}")
        seen.add(route.name)
        routes.append(route)
    return routes


def data_dir() -> Path:
    """Where state lives. The Dockerfile sets BOT_DATA_DIR=/data (a Disco volume)."""
    return Path(os.environ.get("BOT_DATA_DIR", "data"))
