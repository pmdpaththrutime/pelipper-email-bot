"""Turn a real .eml into a redacted test fixture.

Usage:
    uv run python scripts/redact_eml.py <input.eml> <output.eml> [--address you@gmail.com]

Keeps From/Subject/Date and the plain + HTML bodies. Drops every other header
(DKIM/ARC signatures, X-MSFBL, routing, ...) and replaces every URL and the
inbox address, since tracking links and headers can identify the account.
"""

from __future__ import annotations

import argparse
import re
from email import policy
from email.message import EmailMessage
from email.parser import BytesParser
from email.utils import make_msgid
from pathlib import Path

URL_RE = re.compile(r"""https?://[^\s"'<>)]+""")
FIXTURE_ADDRESS = "podcast@example.com"


def redact(raw: bytes, address: str | None) -> bytes:
    src = BytesParser(policy=policy.default).parsebytes(raw)

    urls: dict[str, str] = {}

    def swap_url(match: re.Match[str]) -> str:
        return urls.setdefault(match.group(0), f"https://example.com/redacted/{len(urls) + 1}")

    def scrub(text: str) -> str:
        text = URL_RE.sub(swap_url, text)
        if address:
            text = text.replace(address, FIXTURE_ADDRESS)
        return text

    out = EmailMessage(policy=policy.default)
    for header in ("From", "Subject", "Date"):
        if src[header] is not None:
            out[header] = scrub(str(src[header]))
    out["To"] = FIXTURE_ADDRESS
    out["Message-ID"] = make_msgid(domain="example.com")

    plain = src.get_body(preferencelist=("plain",))
    html = src.get_body(preferencelist=("html",))
    if plain is not None:
        out.set_content(scrub(plain.get_content()))
        if html is not None:
            out.add_alternative(scrub(html.get_content()), subtype="html")
    elif html is not None:
        out.set_content(scrub(html.get_content()), subtype="html")
    return out.as_bytes()


def main() -> None:
    parser = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    parser.add_argument("input", type=Path)
    parser.add_argument("output", type=Path)
    parser.add_argument("--address", help="inbox address to replace with a placeholder")
    args = parser.parse_args()

    args.output.parent.mkdir(parents=True, exist_ok=True)
    args.output.write_bytes(redact(args.input.read_bytes(), args.address))
    print(f"wrote {args.output}")


if __name__ == "__main__":
    main()
