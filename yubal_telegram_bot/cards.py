# This file is a part of yubal-telegram-bot
#
# Copyright (c) 2026 Hearot
# SPDX-License-Identifier: MIT

"""The messages of the bot and their buttons.

A card is a message about a link. Its first paragraph says what the link points to,
its second one, if there is any, what is going on. The buttons contain all that is
needed to handle them, so that they work after a restart of the bot, too.
"""

import html
import re

from telegram import InlineKeyboardButton, InlineKeyboardMarkup, LinkPreviewOptions

from yubal_telegram_bot.links import Link, Target
from yubal_telegram_bot.yubal import Info, Job

# The actions of the buttons. Their data cannot be longer than 64 bytes.
DOWNLOAD = "get"
SUBSCRIBE = "sub"
SHOW = "show"
STOP = "stop"
STOP_ALL = "stopall"
CANCEL = "cancel"

JOB_ID = re.compile(r"[A-Za-z0-9-]{1,48}")

GITHUB_REPOSITORY = "https://github.com/hearot/yubal-telegram-bot"

HELP_TEXT = (
    "🎧 Send me a link from YouTube or YouTube Music, and I will have Yubal download "
    "it into your library: tracks, albums and playlists all work.\n\n"
    "/queue shows the downloads.\n"
    "/clear removes the ended ones from the list.\n"
    "/stopall stops the other ones.\n\n"
    f'See the source code on <a href="{GITHUB_REPOSITORY}">GitHub</a>.'
)
STRANGER_TEXT = (
    "🔒 This bot is private. Your Telegram ID is <code>{id}</code>: "
    "send it to the owner of the bot to be allowed."
)
HINT_TEXT = "🔗 Send me a link from YouTube or YouTube Music."
TOO_MANY_TEXT = "Too many links: only the first {max} were taken."
NOTHING_TO_CLEAR_TEXT = "🧹 There is nothing to clear."
NOTHING_TO_STOP_TEXT = "💤 There is nothing to stop."
EMPTY_QUEUE_TEXT = "💤 There are no downloads."
EXPIRED_TEXT = "This message is gone or too old: send the link again."
STOPPING_TEXT = "⏹ Stopping…"
CANCELLED_TEXT = "✖️ Cancelled."
SUBSCRIBED_TEXT = "🔔 Subscribed: Yubal will download its new tracks, too."
ALREADY_SUBSCRIBED_TEXT = "🔔 Already subscribed."
QUEUED_TEXT = "⏳ Queued…"
FAILED_TEXT = "❌ Failed: Yubal could not download it. Its logs may tell why."
LOST_TEXT = (
    "❔ Yubal does not know this download anymore: "
    "it was restarted, or its list was cleared."
)

KINDS = {"track": "🎵 Track", "album": "💿 Album", "playlist": "📃 Playlist"}

MAX_TITLE_LENGTH = 128
QUEUE_SIZE = 10  # It has to fit in a message of 4096 characters.


def clean(text: object, max_length: int = MAX_TITLE_LENGTH) -> str:
    """Make a text fit in a line and safe to use in HTML."""
    line = " ".join(str(text).split())

    if len(line) > max_length:
        line = f"{line[: max_length - 1]}…"

    return html.escape(line, quote=False)


def count_tracks(count: object) -> str:
    return f"{clean(count)} track{'' if count == 1 else 's'}"


def count_downloads(count: int) -> str:
    return f"{count} download{'' if count == 1 else 's'}"


def make_card(link: Link, info: Info) -> str:
    """Say what a link points to."""
    year = f" ({clean(info.year)})" if info.year else ""
    details = clean(info.artist)

    if info.kind != "track" and info.track_count is not None:
        details += f" · {count_tracks(info.track_count)}"

    return (
        f"{KINDS.get(info.kind) or clean(info.kind)}\n"
        f'<b><a href="{link.url}">{clean(info.title)}</a></b>{year}\n'
        f"{details}"
    )


def make_error(error: Exception) -> str:
    return f"⚠️ {clean(error, 300)}"


def make_error_card(link: Link, error: Exception) -> str:
    """Say what went wrong with a link."""
    return f"{make_error(error)}\n{link.url}"


def get_header(text: str) -> str:
    """Get the first paragraph of a card."""
    return text.split("\n\n")[0]


def add_status(header: str, status: str) -> str:
    return f"{header}\n\n{status}"


def make_status(job: Job) -> str:
    """Say what is going on with a download."""
    match job.status:
        case "pending":
            return QUEUED_TEXT
        case "fetching_info":
            return "🔎 Fetching info…"
        case "downloading":
            return f"⬇️ Downloading… {job.progress:.0f}%"
        case "importing":
            return "📥 Importing…"
        case "completed":
            return _make_stats(job)
        case "failed":
            return FAILED_TEXT
        case "cancelled":
            return "⏹ Stopped."
        case status:
            return f"⏳ {clean(status)}"


def _make_stats(job: Job) -> str:
    if not job.stats:
        return "✅ Done."

    skipped = dict(job.stats.skipped)
    counts = {
        "downloaded": job.stats.success,
        "already there": skipped.pop("file_exists", 0),
        "skipped": sum(skipped.values()),
        "failed": job.stats.failed,
    }
    details = ", ".join(f"{n} {what}" for what, n in counts.items() if n)
    emoji = "⚠️" if counts["failed"] or counts["skipped"] else "✅"

    return f"{emoji} Done: {details or 'nothing to download'}."


def make_queue(jobs: list[Job]) -> str:
    """List the downloads: first the active ones, then the most recent ones."""
    active = [job for job in jobs if not job.is_final]
    recent = [job for job in reversed(jobs) if job.is_final]
    listed = (active + recent)[:QUEUE_SIZE]

    if not listed:
        return EMPTY_QUEUE_TEXT

    paragraphs = []
    for job in listed:
        title = f"<b>{clean(job.url)}</b>"
        if job.info:
            artist = clean(job.info.artist, 64)
            title = f"<b>{clean(job.info.title)}</b> · {artist}"
        paragraphs.append(f"{title}\n{make_status(job)}")

    if len(jobs) > len(listed):
        paragraphs.append(f"…and {len(jobs) - len(listed)} more.")

    return "\n\n".join(paragraphs)


def make_cleared(count: int) -> str:
    """Say how many downloads were removed from the list."""
    if not count:
        return NOTHING_TO_CLEAR_TEXT

    return (
        f"🧹 Removed {count_downloads(count)} from the list. The files are still there."
    )


def make_stop_all(count: int) -> tuple[str, InlineKeyboardMarkup | None]:
    """Ask whether to stop all the downloads."""
    if not count:
        return NOTHING_TO_STOP_TEXT, None

    keyboard = InlineKeyboardMarkup(
        [[_make_button("⏹ Stop all", STOP_ALL)], [_make_button("✖️ Cancel", CANCEL)]]
    )
    return f"⏹ Stop {count_downloads(count)}?", keyboard


def make_stopped(count: int) -> str:
    """Say how many downloads were stopped."""
    if not count:
        return NOTHING_TO_STOP_TEXT

    return f"⏹ Stopped {count_downloads(count)}."


def make_preview(link: Link) -> LinkPreviewOptions:
    return LinkPreviewOptions(url=link.url, prefer_small_media=True)


def make_keyboard(target: Target, kind: str | None) -> InlineKeyboardMarkup | None:
    """Make the buttons of a card. The kind is None if there is no info."""
    track, playlist = target.track, target.playlist
    buttons = []

    if track and kind:
        text = "⬇️ Track" if playlist else "⬇️ Download"
        buttons.append(_make_download_button(text, track))
    if track and playlist:
        buttons.append(_make_button("📃 Whole playlist", f"{SHOW}:{playlist.id}"))
    elif playlist and kind:
        buttons.append(_make_download_button("⬇️ Download", playlist))
        if kind == "playlist":
            buttons.append(_make_button("🔔 Subscribe", f"{SUBSCRIBE}:{playlist.id}"))

    if not buttons:
        return None

    return InlineKeyboardMarkup([buttons, [_make_button("✖️ Cancel", CANCEL)]])


def make_download_keyboard(link: Link) -> InlineKeyboardMarkup:
    return InlineKeyboardMarkup.from_button(_make_download_button("⬇️ Download", link))


def make_stop_keyboard(job_id: str) -> InlineKeyboardMarkup | None:
    if not JOB_ID.fullmatch(job_id):
        return None

    return InlineKeyboardMarkup.from_button(_make_button("⏹ Stop", f"{STOP}:{job_id}"))


def _make_button(text: str, data: str) -> InlineKeyboardButton:
    return InlineKeyboardButton(text, callback_data=data)


def _make_download_button(text: str, link: Link) -> InlineKeyboardButton:
    return _make_button(text, f"{DOWNLOAD}:{link.kind}:{link.id}")
