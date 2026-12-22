"""Check which links are recognised and what is taken from them."""

import pytest

from yubal_telegram_bot import cards, links
from yubal_telegram_bot.links import Link, Target, UnsupportedLink, parse

VIDEO = "abcdEFGH-_0"
LIST = "PL0123456789abcdefghijABCDEFGHIJ-_"
ALBUM = "OLAK5uy_0123456789abcdefghijABCDEFGHIJ-_x"

TRACK = Link(links.TRACK, VIDEO)
PLAYLIST = Link(links.PLAYLIST, LIST)


@pytest.mark.parametrize(
    ("url", "track", "playlist"),
    [
        (f"https://music.youtube.com/watch?v={VIDEO}", TRACK, None),
        (f"https://music.youtube.com/watch?v={VIDEO}&si=x_y", TRACK, None),
        (f"https://www.youtube.com/watch?app=desktop&v={VIDEO}&t=1s", TRACK, None),
        (f"http://m.youtube.com/watch/?v={VIDEO}#x", TRACK, None),
        (f"HTTPS://YOUTUBE.COM/watch?v={VIDEO}", TRACK, None),
        (f"https://youtube.com:443/watch?v={VIDEO}", TRACK, None),
        (f"https://youtu.be/{VIDEO}?si=x", TRACK, None),
        (f"youtu.be/{VIDEO}", TRACK, None),
        (f"https://youtube.com/shorts/{VIDEO}", TRACK, None),
        (f"https://youtube.com/live/{VIDEO}", TRACK, None),
        (f"https://www.youtube-nocookie.com/embed/{VIDEO}", TRACK, None),
        (f"https://music.youtube.com/watch?v={VIDEO}&list={LIST}", TRACK, PLAYLIST),
        (f"https://youtu.be/{VIDEO}?list={LIST}", TRACK, PLAYLIST),
        (f"https://music.youtube.com/playlist?list={LIST}", None, PLAYLIST),
        (f"https://youtube.com/playlist?list={ALBUM}&si=x", None, Link("l", ALBUM)),
        (f"https://music.youtube.com/browse/VL{LIST}", None, PLAYLIST),
        (f"https://youtube.com/embed/videoseries?list={LIST}", None, PLAYLIST),
        # Mixes and personal playlists are left out.
        (f"https://music.youtube.com/watch?v={VIDEO}&list=RDAMVM{VIDEO}", TRACK, None),
        (f"https://music.youtube.com/watch?v={VIDEO}&list=LM", TRACK, None),
        (f"https://youtube.com/watch?v={VIDEO}&list=WL", TRACK, None),
        (f"https://youtube.com/watch?v={VIDEO}&list=bad%20id", TRACK, None),
        (f"https://youtube.com/watch?v=bad&list={LIST}", None, PLAYLIST),
    ],
)
def test_links(url, track, playlist):
    assert parse(url) == Target(track, playlist)


@pytest.mark.parametrize(
    "url",
    [
        f"https://youtube.com.evil.example/watch?v={VIDEO}",
        f"https://evilyoutube.com/watch?v={VIDEO}",
        f"https://evil.example/youtube.com/watch?v={VIDEO}",
        f"https://evil.example/?u=https://youtube.com/watch?v={VIDEO}",
        f"https://evil.example#youtube.com/watch?v={VIDEO}",
        f"https://youtube.com@evil.example/watch?v={VIDEO}",
        f"https://user:pass@youtube.com/watch?v={VIDEO}",
        f"https://evil.example\\@youtube.com/watch?v={VIDEO}",
        f"https://youtube.com\\@evil.example/watch?v={VIDEO}",
        f"https://youtube.com./watch?v={VIDEO}",
        f"https://youtube.com:8000/watch?v={VIDEO}",
        f"https://youtube.com:port/watch?v={VIDEO}",
        f"https://y\u043eutube.com/watch?v={VIDEO}",  # a Cyrillic letter
        f"https://[youtube.com/watch?v={VIDEO}",
        f"ftp://youtube.com/watch?v={VIDEO}",
        f"javascript://youtube.com/watch?v={VIDEO}",
        f"mailto:youtube.com/watch?v={VIDEO}",
        "https://example.com",
        "",
    ],
)
def test_other_links(url):
    assert parse(url) is None


@pytest.mark.parametrize(
    ("url", "text"),
    [
        ("https://youtube.com", links.UNSUPPORTED_TEXT),
        ("https://youtube.com/@channel", links.UNSUPPORTED_TEXT),
        ("https://youtube.com/watch", links.UNSUPPORTED_TEXT),
        ("https://youtube.com/watch?v=short", links.UNSUPPORTED_TEXT),
        (f"https://youtube.com/watch?v={VIDEO}x", links.UNSUPPORTED_TEXT),
        (f"https://youtube.com/watch?v={VIDEO}%0A", links.UNSUPPORTED_TEXT),
        (f"https://youtube.com/watch?v={VIDEO[:-1]}%2F", links.UNSUPPORTED_TEXT),
        (f"https://youtu.be/{VIDEO}/x", links.UNSUPPORTED_TEXT),
        (f"https://youtube.com/{VIDEO}", links.UNSUPPORTED_TEXT),
        ("https://youtube.com/embed/videoseries", links.UNSUPPORTED_TEXT),
        ("https://youtube.com/embed/live_stream?channel=x", links.UNSUPPORTED_TEXT),
        (f"https://youtube.com/playlist?list={'x' * 49}", links.UNSUPPORTED_TEXT),
        ("https://youtube.com/playlist?list=a:b", links.UNSUPPORTED_TEXT),
        (f"https://youtube.com/browse/VL{LIST}", links.UNSUPPORTED_TEXT),
        ("https://music.youtube.com/browse/UCabc", links.UNSUPPORTED_TEXT),
        ("https://music.youtube.com/browse/MPREb_abc", links.ALBUM_PAGE_TEXT),
        (f"https://youtube.com/playlist?list=RD{VIDEO}", links.MIX_TEXT),
        ("https://music.youtube.com/browse/VLRDCLAK5uy_x", links.MIX_TEXT),
        ("https://music.youtube.com/playlist?list=LM", links.PERSONAL_TEXT),
        ("https://youtube.com/playlist?list=LL", links.PERSONAL_TEXT),
        ("https://youtube.com/playlist?list=WL", links.PERSONAL_TEXT),
    ],
)
def test_unsupported_links(url, text):
    with pytest.raises(UnsupportedLink) as error:
        parse(url)
    assert str(error.value) == text


def test_urls_are_rebuilt():
    assert TRACK.url == f"https://music.youtube.com/watch?v={VIDEO}"
    assert PLAYLIST.url == f"https://music.youtube.com/playlist?list={LIST}"


def test_buttons_are_short_enough():
    longest = Link(links.PLAYLIST, "x" * 48)
    markups = [
        cards.make_keyboard(Target(TRACK, longest), "track"),
        cards.make_keyboard(Target(None, longest), "playlist"),
        cards.make_download_keyboard(longest),
        cards.make_stop_keyboard("x" * 48),
    ]
    data = [
        button.callback_data
        for markup in markups
        for row in markup.inline_keyboard
        for button in row
    ]
    assert len(data) == 9
    assert f"both:{longest.id}" in data
    assert all(len(text.encode()) <= 64 for text in data)
    assert cards.make_stop_keyboard("x" * 49) is None
