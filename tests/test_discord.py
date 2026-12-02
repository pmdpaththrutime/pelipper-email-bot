import pytest
import requests

from bot import discord
from bot.discord import DiscordError, format_message, post_webhook
from bot.parse import ParsedEmail


def make_email(body="Hello", name="Spotify", address="no_reply@spotify.com", subject="Subject line"):
    return ParsedEmail(sender_name=name, sender_email=address, subject=subject, body=body)


# -- formatting ------------------------------------------------------------------


def test_layout_matches_the_old_zap():
    text = format_message(make_email(body="Body text"))
    assert text == (
        "**:inbox_tray: Incoming email from Spotify (no_reply@spotify.com)**\n\n"
        "Subject: Subject line\n\n"
        "Body text"
    )


def test_sender_without_a_display_name():
    text = format_message(make_email(name=""))
    assert text.startswith("**:inbox_tray: Incoming email from no_reply@spotify.com**")


def test_role_mention_goes_first():
    text = format_message(make_email(), mention_role_id="123")
    assert text.startswith("<@&123>\n**:inbox_tray:")


def test_long_body_is_truncated_to_the_limit_with_a_gmail_link():
    body = "\n".join(f"line {i} " + "x" * 50 for i in range(200))
    text = format_message(make_email(body=body), gmail_url="https://mail.google.com/mail/#all/abc")
    assert len(text) <= discord.MAX_CONTENT
    assert text.endswith("[Open in Gmail](https://mail.google.com/mail/#all/abc)")
    assert "truncated" in text


def test_body_exactly_at_the_limit_is_not_truncated():
    head_len = len(format_message(make_email(body="")))
    body = "y" * (discord.MAX_CONTENT - head_len)
    text = format_message(make_email(body=body))
    assert len(text) == discord.MAX_CONTENT
    assert "truncated" not in text


def test_huge_subject_cannot_blow_the_limit():
    text = format_message(make_email(subject="s" * 5000, body="b" * 5000))
    assert len(text) <= discord.MAX_CONTENT


# -- posting ---------------------------------------------------------------------


class FakeResponse:
    def __init__(self, status_code, json_body=None, text=""):
        self.status_code = status_code
        self._json = json_body
        self.text = text
        self.headers = {}

    @property
    def ok(self):
        return self.status_code < 400

    def json(self):
        if self._json is None:
            raise ValueError("no json")
        return self._json


class FakeSession:
    def __init__(self, *outcomes):
        self.outcomes = list(outcomes)
        self.calls = []

    def post(self, url, json=None, timeout=None):
        self.calls.append({"url": url, "json": json})
        outcome = self.outcomes.pop(0)
        if isinstance(outcome, Exception):
            raise outcome
        return outcome


def test_payload_suppresses_embeds_and_blocks_stray_mentions():
    session = FakeSession(FakeResponse(204))
    post_webhook("https://discord.test/hook", "hi @everyone", session=session)
    payload = session.calls[0]["json"]
    assert payload["flags"] == discord.SUPPRESS_EMBEDS
    assert payload["allowed_mentions"] == {"parse": [], "roles": []}


def test_only_the_configured_role_may_be_pinged():
    session = FakeSession(FakeResponse(204))
    post_webhook("https://discord.test/hook", "x", role_id="42", session=session)
    assert session.calls[0]["json"]["allowed_mentions"] == {"parse": [], "roles": ["42"]}


def test_rate_limit_is_retried(monkeypatch):
    monkeypatch.setattr(discord.time, "sleep", lambda seconds: None)
    session = FakeSession(FakeResponse(429, {"retry_after": 0.5}), FakeResponse(204))
    post_webhook("https://discord.test/hook", "x", session=session)
    assert len(session.calls) == 2


def test_http_error_raises():
    session = FakeSession(FakeResponse(404, text="Unknown Webhook"))
    with pytest.raises(DiscordError, match="404"):
        post_webhook("https://discord.test/hook", "x", session=session)


def test_network_error_does_not_leak_the_webhook_url():
    secret_url = "https://discord.com/api/webhooks/1234/SUPER-SECRET-TOKEN"
    session = FakeSession(requests.ConnectionError(f"Max retries exceeded with url: {secret_url}"))
    with pytest.raises(DiscordError) as excinfo:
        post_webhook(secret_url, "x", session=session)
    assert "SUPER-SECRET-TOKEN" not in str(excinfo.value)
    assert "SUPER-SECRET-TOKEN" not in repr(excinfo.value.__cause__)
