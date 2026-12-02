from datetime import UTC, datetime, timedelta
from pathlib import Path

import pytest

from bot.config import Route
from bot.gmail import GmailAuthError, RawMessage
from bot.main import process_route
from bot.state import State

FIXTURES = Path(__file__).parent / "fixtures"
WARNING = (FIXTURES / "spotify_warning_3_days.eml").read_bytes()
REMOVED = (FIXTURES / "spotify_removed.eml").read_bytes()

T0 = datetime(2026, 11, 1, 12, 0, tzinfo=UTC)
ROUTE = Route(name="radio", account="ptt", query="removed", webhook_env="UNUSED")


class FakeGmail:
    """Stands in for GmailClient. Messages are added oldest first."""

    def __init__(self):
        self.messages: dict[str, RawMessage] = {}
        self.queries: list[str] = []
        self.search_error: Exception | None = None

    def add(self, message_id: str, raw: bytes, received: datetime) -> None:
        self.messages[message_id] = RawMessage(message_id, f"thread-{message_id}", received, raw)

    def search_message_ids(self, query: str) -> list[str]:
        self.queries.append(query)
        if self.search_error:
            raise self.search_error
        return list(reversed(self.messages))  # newest first, like Gmail

    def get_raw(self, message_id: str) -> RawMessage:
        return self.messages[message_id]


class Poster:
    def __init__(self):
        self.posts: list[str] = []
        self.fail = False

    def __call__(self, route: Route, content: str) -> None:
        if self.fail:
            raise RuntimeError("discord is down")
        self.posts.append(content)


@pytest.fixture
def state(tmp_path):
    s = State(tmp_path / "state.db")
    yield s
    s.close()


def run(gmail, state, post, now, **kwargs):
    return process_route(ROUTE, gmail, state, post, now=now, **kwargs)


def test_mail_from_before_the_first_run_is_never_forwarded(state):
    gmail, post = FakeGmail(), Poster()
    gmail.add("old", WARNING, T0 - timedelta(days=3))

    assert run(gmail, state, post, T0) == 0
    assert post.posts == []

    # ...but mail that arrives after the baseline is.
    gmail.add("new", REMOVED, T0 + timedelta(hours=1))
    assert run(gmail, state, post, T0 + timedelta(hours=2)) == 0
    assert len(post.posts) == 1
    assert "Arc 4 - Episode 10 - The Wish" in post.posts[0]


def test_each_message_is_forwarded_once(state):
    gmail, post = FakeGmail(), Poster()
    run(gmail, state, post, T0)  # establishes the baseline
    gmail.add("a", WARNING, T0 + timedelta(minutes=5))

    for minutes in (10, 15, 20):
        run(gmail, state, post, T0 + timedelta(minutes=minutes))
    assert len(post.posts) == 1


def test_new_messages_post_oldest_first(state):
    gmail, post = FakeGmail(), Poster()
    run(gmail, state, post, T0)
    gmail.add("first", WARNING, T0 + timedelta(minutes=1))
    gmail.add("second", REMOVED, T0 + timedelta(minutes=2))

    run(gmail, state, post, T0 + timedelta(minutes=10))
    assert "Action required" in post.posts[0]
    assert "have been removed" in post.posts[1]


def test_failed_post_is_not_recorded_and_is_retried(state):
    gmail, post = FakeGmail(), Poster()
    run(gmail, state, post, T0)
    gmail.add("a", WARNING, T0 + timedelta(minutes=5))

    post.fail = True
    assert run(gmail, state, post, T0 + timedelta(minutes=10)) == 1
    assert state.status("radio", "a") is None  # not marked: a failure must never lose an alert

    post.fail = False
    assert run(gmail, state, post, T0 + timedelta(minutes=15)) == 0
    assert len(post.posts) == 1
    assert state.status("radio", "a") == "forwarded"


def test_unreadable_email_is_still_forwarded(state):
    gmail, post = FakeGmail(), Poster()
    run(gmail, state, post, T0)
    gmail.add("weird", b"", T0 + timedelta(minutes=5))

    assert run(gmail, state, post, T0 + timedelta(minutes=10)) == 0
    assert len(post.posts) == 1
    assert "Open it in Gmail" in post.posts[0]


def test_search_is_scoped_to_the_baseline(state):
    gmail, post = FakeGmail(), Poster()
    run(gmail, state, post, T0)
    assert gmail.queries[0].startswith("(removed) after:")


def test_gmail_outage_posts_one_notice_per_cooldown(state):
    gmail, post = FakeGmail(), Poster()
    run(gmail, state, post, T0)
    gmail.search_error = GmailAuthError("Google rejected the refresh token (invalid_grant).")

    for minutes in (5, 10, 15):
        assert run(gmail, state, post, T0 + timedelta(minutes=minutes)) == 1
    assert len(post.posts) == 1
    assert "can't sign in to Gmail" in post.posts[0]

    # Once it recovers, the next outage is announced immediately.
    gmail.search_error = None
    run(gmail, state, post, T0 + timedelta(minutes=20))
    gmail.search_error = GmailAuthError("again")
    run(gmail, state, post, T0 + timedelta(minutes=25))
    assert len(post.posts) == 2


def test_dry_run_shows_mail_but_records_nothing(state):
    gmail, post = FakeGmail(), Poster()
    gmail.add("old", WARNING, T0 - timedelta(days=2))

    run(gmail, state, post, T0, persist=False, since=T0 - timedelta(days=7))
    assert len(post.posts) == 1
    assert state.status("radio", "old") is None
    assert state.baseline("radio", T0, create=False) is None


def test_dry_run_without_a_baseline_or_since_does_nothing(state):
    gmail, post = FakeGmail(), Poster()
    gmail.add("old", WARNING, T0 - timedelta(days=2))
    run(gmail, state, post, T0, persist=False)
    assert post.posts == [] and gmail.queries == []
