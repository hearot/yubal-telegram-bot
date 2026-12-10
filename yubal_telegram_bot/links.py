# This file is a part of yubal-telegram-bot
#
# Copyright (c) 2026 Hearot
# SPDX-License-Identifier: MIT

"""Recognise YouTube links.

Yubal does not check the host of a link, so a link is never forwarded: only the IDs
of the video and of the playlist are taken from it, to build a new one.
"""

import re
from dataclasses import dataclass
from urllib.parse import parse_qs, urlsplit

YOUTUBE_HOSTS = {
    "youtube.com",
    "www.youtube.com",
    "m.youtube.com",
    "music.youtube.com",
    "youtube-nocookie.com",
    "www.youtube-nocookie.com",
}
SHORT_HOST = "youtu.be"
MUSIC_HOST = "music.youtube.com"

TRACK = "v"
PLAYLIST = "l"

VIDEO_ID = re.compile(r"[A-Za-z0-9_-]{11}")
PLAYLIST_ID = re.compile(r"[A-Za-z0-9_-]{2,48}")  # It has to fit in a button.
PERSONAL_PLAYLISTS = {"LL", "LM", "WL"}
NOT_VIDEOS = {"videoseries", "live_stream"}  # In /embed/, as long as a video ID.

ALBUM_PAGE_TEXT = (
    "Yubal cannot open the link of an album page: "
    "tap Share → Copy link in YouTube Music, then send that link."
)
MIX_TEXT = "Yubal cannot download mixes and radios: send the link of a track instead."
PERSONAL_TEXT = (
    "Yubal cannot download personal playlists, such as your liked music: "
    "send the link of a public or unlisted playlist instead."
)
UNSUPPORTED_TEXT = "This YouTube link is not a track, an album or a playlist."


class UnsupportedLink(Exception):
    """A YouTube link that cannot be downloaded. Its message is shown to the user."""


@dataclass(frozen=True)
class Link:
    """A track or a playlist (Yubal sees an album as a playlist)."""

    kind: str
    id: str

    @property
    def url(self) -> str:
        if self.kind == TRACK:
            return f"https://music.youtube.com/watch?v={self.id}"

        return f"https://music.youtube.com/playlist?list={self.id}"


@dataclass(frozen=True)
class Target:
    """What a link points to: a track, the playlist it was opened from, or both."""

    track: Link | None
    playlist: Link | None


def make_link(kind: str, id_: str) -> Link | None:
    """Make a link, or return None if the ID is not valid."""
    if kind == TRACK and VIDEO_ID.fullmatch(id_):
        return Link(kind, id_)

    if (
        kind == PLAYLIST
        and PLAYLIST_ID.fullmatch(id_)
        and id_ not in PERSONAL_PLAYLISTS
        and not id_.startswith("RD")  # Mixes are made on the fly.
    ):
        return Link(kind, id_)

    return None


def parse(url: str) -> Target | None:
    """Find what a link points to, or return None if it is not a YouTube link."""
    if "://" not in url:
        url = f"https://{url}"  # Telegram makes a link out of "youtu.be/..." as well.

    try:
        parts = urlsplit(url)
        host, port = parts.hostname, parts.port
    except ValueError:
        return None

    if (
        parts.scheme not in ("http", "https")
        or (host != SHORT_HOST and host not in YOUTUBE_HOSTS)
        or port not in (None, 80, 443)
        or "@" in parts.netloc
    ):
        return None

    video_id, playlist_id = _find_ids(host, parts.path, parse_qs(parts.query))
    track = make_link(TRACK, video_id)
    playlist = make_link(PLAYLIST, playlist_id)

    if not track and not playlist:
        if playlist_id in PERSONAL_PLAYLISTS:
            raise UnsupportedLink(PERSONAL_TEXT)
        if playlist_id.startswith("RD"):
            raise UnsupportedLink(MIX_TEXT)
        raise UnsupportedLink(UNSUPPORTED_TEXT)

    return Target(track, playlist)


def _find_ids(host: str, path: str, query: dict[str, list[str]]) -> tuple[str, str]:
    """Get the ID of the video and of the playlist, which may be empty or invalid."""
    playlist_id = query.get("list", [""])[0]

    if host == SHORT_HOST:
        return path.strip("/"), playlist_id

    match path.strip("/").split("/"):
        case ["watch"]:
            return query.get("v", [""])[0], playlist_id
        case ["shorts" | "live" | "embed", video_id]:
            return "" if video_id in NOT_VIDEOS else video_id, playlist_id
        case ["playlist"]:
            return "", playlist_id
        case ["browse", browse_id] if host == MUSIC_HOST:
            if browse_id.startswith("MPREb_"):
                raise UnsupportedLink(ALBUM_PAGE_TEXT)
            if browse_id.startswith("VL"):
                return "", browse_id.removeprefix("VL")

    return "", ""
