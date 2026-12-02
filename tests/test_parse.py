from email.message import EmailMessage
from pathlib import Path

from bot.parse import EMPTY_BODY_NOTICE, UNREADABLE_NOTICE, parse_message, parse_message_safe

FIXTURES = Path(__file__).parent / "fixtures"


def load(name: str):
    return parse_message((FIXTURES / name).read_bytes())


def build(html: str | None = None, plain: str | None = None) -> bytes:
    msg = EmailMessage()
    msg["From"] = "Someone <someone@example.com>"
    msg["Subject"] = "Test"
    msg.set_content(plain or "plain fallback")
    if html is not None:
        msg.add_alternative(html, subtype="html")
    return msg.as_bytes()


# -- the three real Spotify templates -------------------------------------------


def test_warning_3_days():
    email = load("spotify_warning_3_days.eml")
    assert email.sender_name == "Spotify for Creators"
    assert email.sender_email == "noreply@creators.spotify.com"
    assert email.subject == "[Action required] Episodes of your show may be removed from Spotify"
    assert "Mystery Dungeon: A Path Through Time appears to contain copyright-protected music" in email.body
    assert "respond in the next 3 days" in email.body
    # The button keeps its link, and nbsp padding doesn't leak inside the brackets.
    assert "[**Respond now**](https://example.com/redacted/" in email.body


def test_reminder_24_hours():
    email = load("spotify_reminder_24_hours.eml")
    assert "remind you" in email.body
    assert "respond in the next 24 hours" in email.body
    assert "[**Respond now**](https://example.com/redacted/" in email.body


def test_removal_notice_has_episode_title_and_appeal_link():
    email = load("spotify_removed.eml")
    assert email.sender_name == "Spotify"
    assert email.sender_email == "no_reply@spotify.com"
    assert "Title: Arc 4 - Episode 10 - The Wish" in email.body
    assert "[here](https://example.com/redacted/" in email.body
    assert "five (5) days" in email.body


def test_headers_footers_and_hidden_text_are_removed():
    for name in ("spotify_warning_3_days.eml", "spotify_reminder_24_hours.eml", "spotify_removed.eml"):
        body = load(name).body
        for noise in ("Terms of Service", "Terms of Use", "Privacy Policy", "Twitter", "Get Spotify for",
                      "Spotify USA Inc", "Spotify AB", "Podcasters Launch", "<p>", "&nbsp;"):
            assert noise not in body, f"{noise!r} leaked into {name}"
    # The hidden preheader repeats the first sentence; it must not be included.
    assert "about this issue" not in load("spotify_warning_3_days.eml").body


def test_no_empty_link_markup():
    for name in ("spotify_warning_3_days.eml", "spotify_reminder_24_hours.eml", "spotify_removed.eml"):
        assert "[]" not in load(name).body


# -- generic behavior ------------------------------------------------------------


def test_footer_comment_cuts_everything_after_it():
    html = "<body><p>Real content</p><!-- Start footer --><p>Unsubscribe nonsense</p></body>"
    body = parse_message(build(html)).body
    assert body == "Real content"


def test_footer_class_cuts_footer_but_keeps_earlier_content():
    html = '<body><table><tr><td><p>Real content</p></td></tr></table><table class="footer-root"><tr><td>Junk</td></tr></table></body>'
    assert parse_message(build(html)).body == "Real content"


def test_footer_cut_never_empties_the_message():
    # A "footer" class wrapping the whole body would remove everything; fall back to the uncut text.
    html = '<body><div class="footer-wrap"><p>Important text</p></div></body>'
    assert parse_message(build(html)).body == "Important text"


def test_hidden_elements_and_images_are_dropped():
    html = (
        '<body><div style="display:none">secret preheader</div>'
        '<a href="https://example.com/x"><img src="https://example.com/logo.png" alt="Logo"></a>'
        "<p>Visible</p></body>"
    )
    assert parse_message(build(html)).body == "Visible"


def test_adjacent_table_cells_do_not_run_together():
    html = "<table><tr><td>Left</td><td>Right</td></tr></table>"
    body = parse_message(build(html)).body
    assert "Left" in body and "Right" in body and "LeftRight" not in body


def test_plain_text_fallback_strips_stray_tags():
    body = parse_message(build(html=None, plain="Hello <p>there</p>")).body
    assert body == "Hello there"


def test_html_with_no_visible_text_falls_back_to_plain():
    body = parse_message(build(html="<body><img src='x'></body>", plain="plain version")).body
    assert body == "plain version"


def test_message_with_no_body_gets_a_notice_not_an_empty_string():
    msg = EmailMessage()
    msg["From"] = "a@example.com"
    msg["Subject"] = "Nothing here"
    assert parse_message(msg.as_bytes()).body == EMPTY_BODY_NOTICE


def test_subject_whitespace_is_normalized():
    msg = EmailMessage()
    msg["From"] = "a@example.com"
    msg["Subject"] = "  Spaced    out  "
    msg.set_content("x")
    assert parse_message(msg.as_bytes()).subject == "Spaced out"


def test_parse_message_safe_always_returns_something(monkeypatch):
    import bot.parse as parse_module

    def boom(raw):
        raise RuntimeError("parser exploded")

    monkeypatch.setattr(parse_module, "parse_message", boom)
    email = parse_message_safe(b"whatever")
    assert email.body == UNREADABLE_NOTICE
