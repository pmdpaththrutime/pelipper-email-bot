"""Entry point. One invocation = one polling pass, then exit (run by Disco's cron).

    python -m bot.main                         # forward new alerts for every route
    python -m bot.main --dry-run --since 2026-10-20
                                               # print what would be forwarded, change nothing
    python -m bot.main --replay-id <gmail-id>  # re-post one Gmail message (like Zapier's sample test)
    python -m bot.main --replay-eml file.eml   # post a local .eml (no Gmail access needed)
"""

from __future__ import annotations

import argparse
import logging
import sys
from collections.abc import Callable
from contextlib import nullcontext
from datetime import UTC, datetime
from pathlib import Path
from typing import Protocol

from bot.config import ConfigError, Route, data_dir, load_routes
from bot.discord import DiscordError, format_message, gmail_thread_url, post_webhook
from bot.gmail import GmailAuthError, GmailClient, GmailError, RawMessage
from bot.parse import parse_message_safe
from bot.state import State, run_lock

log = logging.getLogger("bot")

# Search a little before the baseline in case of clock skew; the exact cutoff is
# enforced on each message's internalDate afterwards.
SEARCH_MARGIN_SECONDS = 3600
FAILURE_NOTICE_COOLDOWN_SECONDS = 6 * 3600

Poster = Callable[[Route, str], None]


class GmailLike(Protocol):
    def search_message_ids(self, query: str) -> list[str]: ...
    def get_raw(self, message_id: str) -> RawMessage: ...


def process_route(
    route: Route,
    gmail: GmailLike,
    state: State,
    post: Poster,
    *,
    now: datetime,
    persist: bool = True,
    since: datetime | None = None,
) -> int:
    """Forward new matching emails for one route. Returns the number of failures."""
    baseline = since or state.baseline(route.name, now, create=persist)
    if baseline is None:
        log.info("[%s] no baseline yet; a real run would set it to now, so there is nothing to show", route.name)
        return 0

    query = f"({route.query}) after:{int(baseline.timestamp()) - SEARCH_MARGIN_SECONDS}"
    try:
        message_ids = gmail.search_message_ids(query)
    except GmailError as exc:
        log.error("[%s] Gmail search failed: %s", route.name, exc)
        if persist and state.should_notify_failure(route.name, now, FAILURE_NOTICE_COOLDOWN_SECONDS):
            _notify_failure(route, post, exc)
        return 1
    if persist:
        state.clear_failure_notice(route.name)  # Gmail works again; the next outage may notify right away

    failures = 0
    for message_id in reversed(message_ids):  # Gmail returns newest first; post oldest first
        if state.status(route.name, message_id):
            continue
        try:
            message = gmail.get_raw(message_id)
            if message.internal_date < baseline:
                if persist:
                    state.mark(route.name, message_id, "skipped", now)
                continue
            content = format_message(
                parse_message_safe(message.raw),
                mention_role_id=route.mention_role_id,
                gmail_url=gmail_thread_url(message.thread_id),
            )
            post(route, content)  # post FIRST, then record: a crash in between means a duplicate, never a miss
            if persist:
                state.mark(route.name, message_id, "forwarded", now)
            log.info("[%s] forwarded %s", route.name, message_id)
        except Exception as exc:
            failures += 1
            log.error("[%s] could not forward %s: %s", route.name, message_id, _describe(exc))
    return failures


def _notify_failure(route: Route, post: Poster, exc: Exception) -> None:
    kind = "can't sign in to Gmail" if isinstance(exc, GmailAuthError) else "can't read Gmail"
    try:
        post(
            route,
            f":warning: **Email bot problem:** the bot {kind} for route `{route.name}`, "
            f"so new alerts may be missed until this is fixed.\n{exc}",
        )
    except Exception as notify_exc:
        log.error("[%s] could not post the failure notice: %s", route.name, _describe(notify_exc))


def _describe(exc: Exception) -> str:
    return str(exc) or type(exc).__name__


# -- CLI ------------------------------------------------------------------------


def make_poster(*, dry_run: bool) -> Poster:
    def post(route: Route, content: str) -> None:
        if dry_run:
            print(f"----- would post to route '{route.name}' ({len(content)} chars) -----\n{content}\n")
        else:
            post_webhook(route.webhook_url, content, role_id=route.mention_role_id)

    return post


def build_parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(prog="python -m bot.main", description=__doc__.split("\n\n")[0])
    parser.add_argument("--routes-file", type=Path, default=Path("routes.toml"))
    parser.add_argument("--route", help="only this route (default: all)")
    parser.add_argument("--dry-run", action="store_true", help="print messages instead of posting; nothing is recorded as forwarded")
    parser.add_argument("--since", type=_parse_since, help="override the baseline for this run only (ISO date/time, UTC)")
    replay = parser.add_mutually_exclusive_group()
    replay.add_argument("--replay-id", metavar="GMAIL_ID", help="re-post one Gmail message, ignoring baseline and dedupe")
    replay.add_argument("--replay-eml", type=Path, metavar="FILE", help="post a local .eml file")
    return parser


def _parse_since(value: str) -> datetime:
    parsed = datetime.fromisoformat(value)
    return parsed if parsed.tzinfo else parsed.replace(tzinfo=UTC)


def main(argv: list[str] | None = None) -> int:
    try:
        sys.stdout.reconfigure(encoding="utf-8")  # emoji/smart quotes in --dry-run output on Windows
    except (AttributeError, OSError):
        pass
    logging.basicConfig(level=logging.INFO, format="%(asctime)s %(levelname)s %(message)s", stream=sys.stderr)
    args = build_parser().parse_args(argv)

    try:
        routes = load_routes(args.routes_file)
        if args.route:
            routes = [r for r in routes if r.name == args.route]
            if not routes:
                raise ConfigError(f"No route named {args.route!r}")
        post = make_poster(dry_run=args.dry_run)

        if args.replay_eml:
            return _replay(routes[0], args.replay_eml.read_bytes(), "", post)
        if args.replay_id:
            route = routes[0]
            message = GmailClient(*route.gmail_credentials()).get_raw(args.replay_id)
            return _replay(route, message.raw, message.thread_id, post)
        return _poll(routes, post, dry_run=args.dry_run, since=args.since)
    except (ConfigError, GmailError, DiscordError) as exc:
        log.error("%s", exc)
        return 1


def _replay(route: Route, raw: bytes, thread_id: str, post: Poster) -> int:
    content = format_message(
        parse_message_safe(raw),
        mention_role_id=route.mention_role_id,
        gmail_url=gmail_thread_url(thread_id) if thread_id else None,
    )
    post(route, content)
    return 0


def _poll(routes: list[Route], post: Poster, *, dry_run: bool, since: datetime | None) -> int:
    directory = data_dir()
    with (nullcontext(True) if dry_run else run_lock(directory / "run.lock")) as acquired:
        if not acquired:
            log.warning("Another run is still in progress; skipping this one")
            return 0
        state = State(directory / "state.db")
        try:
            failures = 0
            for route in routes:
                try:
                    gmail = GmailClient(*route.gmail_credentials())
                except ConfigError as exc:
                    log.error("[%s] %s", route.name, exc)
                    failures += 1
                    continue
                failures += process_route(
                    route, gmail, state, post, now=datetime.now(UTC), persist=not dry_run, since=since
                )
            return 1 if failures else 0
        finally:
            state.close()


if __name__ == "__main__":
    sys.exit(main())
