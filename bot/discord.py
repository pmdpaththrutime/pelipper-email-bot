"""Format emails as Discord messages and post them through a webhook."""

from __future__ import annotations

import logging
import time

import requests

from bot.parse import ParsedEmail

log = logging.getLogger(__name__)

MAX_CONTENT = 2000  # Discord's message length limit
SUPPRESS_EMBEDS = 1 << 2  # webhook message flag: no link previews
MAX_SUBJECT = 300
TIMEOUT = 15


class DiscordError(Exception):
    """Posting failed. Messages never include the webhook URL (it is a secret)."""


def gmail_thread_url(thread_id: str) -> str:
    return f"https://mail.google.com/mail/#all/{thread_id}"


def format_message(
    email: ParsedEmail,
    *,
    mention_role_id: str | None = None,
    gmail_url: str | None = None,
) -> str:
    """Same layout as the old Zap: a header line, the subject, then the body."""
    who = f"{email.sender_name} ({email.sender_email})" if email.sender_name else email.sender_email
    head = ""
    if mention_role_id:
        head += f"<@&{mention_role_id}>\n"
    head += f"**:inbox_tray: Incoming email from {who}**\n\nSubject: {email.subject[:MAX_SUBJECT]}\n\n"

    if len(head) + len(email.body) <= MAX_CONTENT:
        return head + email.body

    tail = "\n\n… *(truncated)*" + (f" [Open in Gmail]({gmail_url})" if gmail_url else "")
    budget = max(MAX_CONTENT - len(head) - len(tail), 0)
    body = email.body[:budget]
    cut = body.rfind("\n")
    if cut > budget * 0.6:  # prefer ending on a line boundary
        body = body[:cut]
    return head + body.rstrip() + tail


def post_webhook(
    url: str,
    content: str,
    *,
    role_id: str | None = None,
    session: requests.Session | None = None,
    max_attempts: int = 4,
) -> None:
    """POST to a Discord webhook, honoring rate limits.

    Mentions are disabled except for the configured role, so text inside an email
    (``@everyone``, ``<@&id>``) can never ping anyone.
    """
    http = session or requests.Session()
    payload = {
        "content": content,
        "flags": SUPPRESS_EMBEDS,
        "allowed_mentions": {"parse": [], "roles": [role_id] if role_id else []},
    }
    for attempt in range(1, max_attempts + 1):
        try:
            resp = http.post(url, json=payload, timeout=TIMEOUT)
        except requests.RequestException as exc:
            # Don't chain/format the exception: it can contain the webhook URL.
            raise DiscordError(f"Could not reach Discord ({type(exc).__name__})") from None
        if resp.status_code == 429 and attempt < max_attempts:
            time.sleep(min(_retry_after(resp), 30))
            continue
        if resp.ok:
            return
        raise DiscordError(f"Discord returned HTTP {resp.status_code}: {resp.text[:200]}")
    raise DiscordError("Discord rate limit not clearing")


def _retry_after(resp: requests.Response) -> float:
    try:
        return float(resp.json().get("retry_after", 1))
    except (ValueError, AttributeError):
        return float(resp.headers.get("Retry-After", 1) or 1)
