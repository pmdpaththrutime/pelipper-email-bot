"""One-time helper: authorize the bot to read a Gmail inbox and print a refresh token.

Run this on your own computer (it opens a browser), not on the server:

    uv run --group auth python scripts/get_refresh_token.py <client_id> <client_secret>

Sign in as the inbox's Google account, approve read-only access, then store the
printed values with `disco env:set GMAIL_<ACCOUNT>_...=...`.
"""

from __future__ import annotations

import argparse

from google_auth_oauthlib.flow import InstalledAppFlow

SCOPES = ["https://www.googleapis.com/auth/gmail.readonly"]


def main() -> None:
    parser = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    parser.add_argument("client_id")
    parser.add_argument("client_secret")
    args = parser.parse_args()

    flow = InstalledAppFlow.from_client_config(
        {
            "installed": {
                "client_id": args.client_id,
                "client_secret": args.client_secret,
                "auth_uri": "https://accounts.google.com/o/oauth2/auth",
                "token_uri": "https://oauth2.googleapis.com/token",
                "redirect_uris": ["http://localhost"],
            }
        },
        SCOPES,
    )
    # access_type=offline + prompt=consent make Google return a refresh token every time.
    creds = flow.run_local_server(port=0, access_type="offline", prompt="consent")
    if not creds.refresh_token:
        raise SystemExit("Google did not return a refresh token. Remove the app at myaccount.google.com/permissions and retry.")
    print("\nRefresh token (keep it secret):\n")
    print(creds.refresh_token)


if __name__ == "__main__":
    main()
