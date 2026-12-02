"""Turn a raw RFC 822 email into a sender, subject, and Markdown body for Discord.

The cleaner is deliberately generic (no per-sender templates) so new Spotify
templates, or other senders, keep working. Its guiding rule: never produce an
empty body. Every stage falls back to something more permissive.
"""

from __future__ import annotations

import logging
import re
from dataclasses import dataclass
from datetime import datetime
from email import policy
from email.message import EmailMessage
from email.parser import BytesParser
from email.utils import parseaddr, parsedate_to_datetime

from bs4 import BeautifulSoup, Comment, Doctype
from bs4.element import PageElement
from markdownify import MarkdownConverter

log = logging.getLogger(__name__)

EMPTY_BODY_NOTICE = "*(No readable text in this email. Open it in Gmail.)*"
UNREADABLE_NOTICE = "*(This email could not be parsed. Open it in Gmail.)*"

_FOOTER_COMMENT_RE = re.compile(r"\bstart\s+footer\b", re.I)
_FOOTER_CLASS_RE = re.compile(r"footer", re.I)
_HIDDEN_STYLE_RE = re.compile(r"display\s*:\s*none|visibility\s*:\s*hidden", re.I)
_INVISIBLE_CHARS_RE = re.compile("[​-‏⁠﻿͏]")
_NOISE_TAGS = ("script", "style", "head", "title", "img", "svg", "noscript")
# Layout tags become paragraphs so adjacent cells don't run together and
# markdownify doesn't emit Markdown tables for table-based email layouts.
_LAYOUT_TAGS = ("table", "thead", "tbody", "tfoot", "tr", "td", "th", "div", "center", "section", "article", "header", "main")


@dataclass(frozen=True)
class ParsedEmail:
    sender_name: str
    sender_email: str
    subject: str
    body: str  # Markdown, never empty
    date: datetime | None = None


def parse_message(raw: bytes) -> ParsedEmail:
    msg = BytesParser(policy=policy.default).parsebytes(raw)
    name, address = parseaddr(str(msg["From"] or ""))
    return ParsedEmail(
        sender_name=name.strip(),
        sender_email=address.strip(),
        subject=" ".join(str(msg["Subject"] or "").split()),
        body=message_body(msg),
        date=_parse_date(msg["Date"]),
    )


def parse_message_safe(raw: bytes) -> ParsedEmail:
    """Like parse_message, but a bad email still yields something to forward."""
    try:
        return parse_message(raw)
    except Exception:
        log.exception("Could not parse email; forwarding a placeholder instead")
        return ParsedEmail("", "unknown sender", "(unreadable email)", UNREADABLE_NOTICE)


def message_body(msg: EmailMessage) -> str:
    html_part = msg.get_body(preferencelist=("html",))
    if html_part is not None:
        try:
            body = html_to_markdown(html_part.get_content())
        except Exception:
            log.exception("HTML cleanup failed; falling back to the plain-text part")
            body = ""
        if body:
            return body

    plain_part = msg.get_body(preferencelist=("plain",))
    if plain_part is not None:
        body = plain_to_text(plain_part.get_content())
        if body:
            return body
    return EMPTY_BODY_NOTICE


def html_to_markdown(html: str) -> str:
    """Visible body text as Markdown: no header/footer chrome, links preserved."""
    return _clean(html, cut_footer=True) or _clean(html, cut_footer=False)


def plain_to_text(text: str) -> str:
    # Some senders leave stray HTML (e.g. a literal <p>) in the text/plain part.
    return _normalize(re.sub(r"</?[a-zA-Z][^>]*>", "", text))


def _clean(html: str, *, cut_footer: bool) -> str:
    soup = BeautifulSoup(html, "html.parser")

    for node in soup.find_all(string=lambda s: isinstance(s, (Comment, Doctype)) and not (cut_footer and _is_footer_comment(s))):
        node.extract()
    if cut_footer:
        marker = soup.find(string=_is_footer_comment)
        if marker is not None:
            _remove_from(marker)
        footer = soup.find(class_=_FOOTER_CLASS_RE)
        if footer is not None:
            _remove_from(footer)
        for node in soup.find_all(string=lambda s: isinstance(s, Comment)):
            node.extract()

    for el in soup(_NOISE_TAGS):
        el.extract()
    for el in soup.find_all(style=_HIDDEN_STYLE_RE):
        el.extract()
    for a in soup.find_all("a"):
        if not a.get_text(strip=True):  # e.g. a link that only wrapped a logo image
            a.extract()
    for el in soup.find_all(_LAYOUT_TAGS):
        el.name = "p"
    for s in soup.find_all(string=lambda s: "\xa0" in s):
        s.replace_with(s.replace("\xa0", " "))

    return _normalize(MarkdownConverter(heading_style="ATX", bullets="-").convert_soup(soup))


def _is_footer_comment(node: object) -> bool:
    return isinstance(node, Comment) and bool(_FOOTER_COMMENT_RE.search(node))


def _remove_from(node: PageElement) -> None:
    """Remove ``node`` and everything after it in document order.

    Ancestors are kept (only their later siblings go), so content before ``node`` survives.
    """
    current: PageElement | None = node
    while current is not None and not isinstance(current, BeautifulSoup):
        for sibling in list(current.next_siblings):
            sibling.extract()
        current = current.parent
    node.extract()


def _normalize(text: str) -> str:
    text = _INVISIBLE_CHARS_RE.sub("", text).replace("\r\n", "\n").replace("\r", "\n")
    lines = [line.strip() for line in text.split("\n")]
    out: list[str] = []
    for line in lines:
        if line or (out and out[-1]):  # collapse runs of blank lines into one
            out.append(line)
    return "\n".join(out).strip()


def _parse_date(value: object) -> datetime | None:
    try:
        return parsedate_to_datetime(str(value)) if value else None
    except (TypeError, ValueError):
        return None
