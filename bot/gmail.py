"""Minimal Gmail REST client: refresh-token auth, search, and raw message fetch."""

from __future__ import annotations

import base64
import logging
import time
from dataclasses import dataclass
from datetime import UTC, datetime

import requests

log = logging.getLogger(__name__)

TOKEN_URL = "https://oauth2.googleapis.com/token"
API_BASE = "https://gmail.googleapis.com/gmail/v1/users/me"
TIMEOUT = 20


class GmailError(Exception):
    """Gmail could not be read."""


class GmailAuthError(GmailError):
    """Credentials are missing, revoked, or expired. Needs a human."""


@dataclass(frozen=True)
class RawMessage:
    id: str
    thread_id: str
    internal_date: datetime  # when Gmail received it (UTC)
    raw: bytes  # full RFC 822 message


class GmailClient:
    def __init__(
        self,
        client_id: str,
        client_secret: str,
        refresh_token: str,
        session: requests.Session | None = None,
    ) -> None:
        self._client_id = client_id
        self._client_secret = client_secret
        self._refresh_token = refresh_token
        self._http = session or requests.Session()
        self._access_token: str | None = None
        self._expires_at = 0.0

    # -- auth ---------------------------------------------------------------

    def _token(self) -> str:
        if self._access_token and time.time() < self._expires_at - 60:
            return self._access_token
        try:
            resp = self._http.post(
                TOKEN_URL,
                data={
                    "client_id": self._client_id,
                    "client_secret": self._client_secret,
                    "refresh_token": self._refresh_token,
                    "grant_type": "refresh_token",
                },
                timeout=TIMEOUT,
            )
        except requests.RequestException as exc:
            raise GmailError(f"Could not reach Google's token endpoint ({type(exc).__name__})") from None
        if resp.status_code in (400, 401):
            error = _error_code(resp)
            raise GmailAuthError(
                f"Google rejected the refresh token ({error}). "
                "Re-run scripts/get_refresh_token.py and update the GMAIL_*_REFRESH_TOKEN env var."
            )
        if not resp.ok:
            raise GmailError(f"Token refresh failed with HTTP {resp.status_code}")
        body = resp.json()
        self._access_token = body["access_token"]
        self._expires_at = time.time() + float(body.get("expires_in", 3600))
        return self._access_token

    # -- requests -----------------------------------------------------------

    def _get(self, path: str, params: dict | None = None) -> dict:
        last_status = None
        for attempt in range(3):
            try:
                resp = self._http.get(
                    f"{API_BASE}{path}",
                    params=params,
                    headers={"Authorization": f"Bearer {self._token()}"},
                    timeout=TIMEOUT,
                )
            except requests.RequestException as exc:
                if attempt == 2:
                    raise GmailError(f"Could not reach Gmail ({type(exc).__name__})") from None
                time.sleep(2**attempt)
                continue
            if resp.status_code == 401:
                self._access_token = None  # force a refresh and retry
                last_status = 401
                continue
            if resp.status_code == 429 or resp.status_code >= 500:
                last_status = resp.status_code
                time.sleep(2**attempt)
                continue
            if not resp.ok:
                raise GmailError(f"Gmail API returned HTTP {resp.status_code}: {resp.text[:200]}")
            return resp.json()
        if last_status == 401:
            raise GmailAuthError("Gmail rejected the access token repeatedly")
        raise GmailError(f"Gmail API kept failing (last HTTP {last_status})")

    # -- API ----------------------------------------------------------------

    def search_message_ids(self, query: str, max_results: int = 500) -> list[str]:
        """Message IDs matching a Gmail search query, newest first."""
        ids: list[str] = []
        page_token = None
        while len(ids) < max_results:
            params = {"q": query, "maxResults": 100}
            if page_token:
                params["pageToken"] = page_token
            data = self._get("/messages", params)
            ids.extend(m["id"] for m in data.get("messages", []))
            page_token = data.get("nextPageToken")
            if not page_token:
                break
        return ids[:max_results]

    def get_raw(self, message_id: str) -> RawMessage:
        data = self._get(f"/messages/{message_id}", {"format": "raw"})
        return RawMessage(
            id=data["id"],
            thread_id=data["threadId"],
            internal_date=datetime.fromtimestamp(int(data["internalDate"]) / 1000, UTC),
            raw=base64.urlsafe_b64decode(data["raw"] + "=" * (-len(data["raw"]) % 4)),
        )


def _error_code(resp: requests.Response) -> str:
    try:
        return str(resp.json().get("error", "unknown error"))
    except ValueError:
        return "unknown error"
