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
from urllib.parse import urlsplit

from telegram import InlineKeyboardButton, InlineKeyboardMarkup, LinkPreviewOptions

from yubal_telegram_bot.links import Link, Target, UnsupportedLink, parse
from yubal_telegram_bot.yubal import (
    SMART_PRESETS,
    Info,
    Job,
    LibraryStats,
    LibraryStatus,
    Server,
    Subscription,
)

# The actions of the buttons. Their data cannot be longer than 64 bytes.
DOWNLOAD = "get"
SUBSCRIBE = "sub"
BOTH = "both"
SHOW = "show"
STOP = "stop"
RETRY = "retry"
STOP_ALL = "stopall"
CANCEL = "cancel"

JOB_ID = re.compile(r"[A-Za-z0-9-]{1,48}")

GITHUB_REPOSITORY = "https://github.com/hearot/yubal-telegram-bot"

HELP_TEXT = (
    "🎧 Send me a link from YouTube or YouTube Music, and I will have Yubal download "
    "it into your library: tracks, albums and playlists all work.\n\n"
    "/queue shows the downloads.\n"
    "/status checks Yubal and library scanning.\n"
    "On supported servers, /retry lists failed tracks and /library shows statistics.\n\n"
    f'See the source code on <a href="{GITHUB_REPOSITORY}">GitHub</a>.'
)
ADMIN_HELP = (
    "\n\n<b>Private admin commands</b>\n"
    "/subscriptions lists, pauses, resumes and removes playlists.\n"
    "/subscribe accepts a playlist URL and optional smart presets "
    "(never_played, favorites, rediscover).\n"
    "/sync queues all active subscriptions.\n"
    "/rescan requests a library scan on supported servers.\n"
    "/clear removes finished jobs. /stopall stops active jobs."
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
        case "completed" | "failed" | "cancelled":
            return _make_result(job)
        case status:
            return f"⏳ {clean(status)}"


def _make_result(job: Job) -> str:
    if job.status == "cancelled":
        result = "⏹ Stopped."
    elif job.status == "failed":
        result = FAILED_TEXT
    elif job.outcome == "partial":
        result = "⚠️ Partial download."
    else:
        result = "✅ Done."

    if job.stats:
        details, warning = _make_stats(job)
        if result == "✅ Done." and warning:
            result = "⚠️ Done."
        result = f"{result[:-1]}: {details}."

    lines = [result]
    if job.playlist_preserved:
        lines.append("📃 Previous playlist preserved.")
    if job.library_changes:
        changes = " · ".join(
            f"{key} {count}" for key, count in job.library_changes.items()
        )
        lines.append(f"Library · {changes}")
    if imported := job.library_import:
        match imported.status:
            case "pending" | "scanning" | "scanned":
                lines.append(f"Library scan · {imported.status}")
            case "verified":
                count = imported.verified_tracks
                details = f" · {count_tracks(count)}" if count is not None else ""
                lines.append(f"Library import verified{details}")
            case "failed":
                lines.append("⚠️ Library import failed.")
    return "\n".join(lines)


def _make_stats(job: Job) -> tuple[str, bool]:
    skipped = dict(job.stats.skipped)
    skipped.pop("not_requested", None)  # Deliberately excluded from a retry.
    counts = {
        "downloaded": job.stats.success,
        "already there": skipped.pop("file_exists", 0),
        "skipped": sum(skipped.values()),
        "failed": job.stats.failed,
    }
    details = ", ".join(f"{n} {what}" for what, n in counts.items() if n)
    return details or "nothing to download", bool(counts["failed"] or counts["skipped"])


def _queue_title(job: Job) -> str:
    if job.info:
        return f"<b>{clean(job.info.title)}</b> · {clean(job.info.artist, 64)}"

    # Jobs can originate in other clients. Never send their raw URLs to Telegram.
    try:
        target = parse(job.url)
    except UnsupportedLink:
        target = None
    if target and (link := target.track or target.playlist):
        return f"<b>{link.url}</b>"
    return "<b>Download</b>"


def make_queue(jobs: list[Job]) -> str:
    """List the downloads: first the active ones, then the most recent ones."""
    active = [job for job in jobs if not job.is_final]
    recent = [job for job in reversed(jobs) if job.is_final]
    listed = (active + recent)[:QUEUE_SIZE]

    if not listed:
        return EMPTY_QUEUE_TEXT

    paragraphs = []
    for job in listed:
        paragraph = f"{_queue_title(job)}\n{make_status(job)}"
        if (
            len(
                html.unescape("\n\n".join([*paragraphs, paragraph])).encode("utf-16-le")
            )
            > 8000
        ):
            break
        paragraphs.append(paragraph)

    if len(jobs) > len(paragraphs):
        paragraphs.append(f"…and {len(jobs) - len(paragraphs)} more.")

    return "\n\n".join(paragraphs)


def make_server_status(server: Server, library: LibraryStatus | None) -> str:
    name = "Yubal-sec" if server.is_sec else "Yubal"
    version = f" {clean(server.version)}" if server.version else ""
    lines = [f"🟢 {name}{version} is reachable."]
    if server.needs_key and not server.is_key_accepted:
        lines.append("🔒 Check the bot’s Yubal API key.")
    elif library and library.enabled:
        pending = " · changes pending" if library.pending else ""
        lines.append(
            f"Library · {clean(library.status)} · revision {library.revision}{pending}"
        )
    elif library:
        lines.append("Library scanning is disabled.")
    else:
        lines.append("Library status is unavailable on this server.")
    return "\n".join(lines)


def make_library(stats: LibraryStats) -> str:
    return (
        f"🎵 <b>Library</b>\n{count_tracks(stats.tracks)} · "
        f"{stats.albums} albums · {stats.artists} artists\n"
        f"{stats.missing} missing · {stats.without_lyrics} without lyrics · "
        f"{stats.without_cover} without cover art"
    )


def make_retries(jobs: list[Job]) -> tuple[str, InlineKeyboardMarkup | None]:
    rows = []
    for job in reversed(jobs):
        if job.is_final and job.retryable_tracks > 0 and JOB_ID.fullmatch(job.id):
            title = job.info.title if job.info else job.id
            label = f"{' '.join(title.split())[:40]} ({job.retryable_tracks})"
            rows.append([_make_button(label, f"{RETRY}:{job.id}")])
            if len(rows) == QUEUE_SIZE:
                break
    if not rows:
        return "There is nothing to retry.", None
    return "🔁 Choose a download to retry its failed tracks.", InlineKeyboardMarkup(
        rows
    )


def make_subscriptions(
    items: list[Subscription], page: int = 0
) -> tuple[str, InlineKeyboardMarkup | None]:
    if not items:
        return "There are no subscriptions.", None
    last = (len(items) - 1) // QUEUE_SIZE
    page = min(page, last)
    offset = page * QUEUE_SIZE
    rows = []
    for item in items[offset : offset + QUEUE_SIZE]:
        state = "🔔" if item.enabled else "⏸"
        name = " ".join(item.name.split())[:48]
        rows.append([_make_button(f"{state} {name}", f"manage:{item.id}")])
    navigation = []
    if page:
        navigation.append(_make_button("‹ Previous", f"subs:{page - 1}"))
    if page < last:
        navigation.append(_make_button("Next ›", f"subs:{page + 1}"))
    if navigation:
        rows.append(navigation)
    return f"<b>Subscriptions</b> · {len(items)}", InlineKeyboardMarkup(rows)


def make_subscription(
    item: Subscription, smart: bool
) -> tuple[str, InlineKeyboardMarkup]:
    state = "Active" if item.enabled else "Paused"
    text = f"<b>{clean(item.name)}</b> · {state}"
    if item.last_synced_at:
        text += f"\nLast sync · {clean(item.last_synced_at)}"
    toggle = "Pause" if item.enabled else "Resume"
    rows = [
        [
            _make_button(toggle, f"{toggle.lower()}:{item.id}"),
            _make_button("Sync now", f"sync:{item.id}"),
        ],
        [_make_button("Unsubscribe", f"remove:{item.id}")],
        [_make_button("‹ Subscriptions", "subs:0")],
    ]
    if smart:
        text += "\n\nSelect smart playlists for this subscription."
        for index, (preset, label) in enumerate(SMART_PRESETS.items(), 1):
            selected = preset in item.smart_playlists
            action = "drop" if selected else "add"
            marker = "☑️" if selected else "◻️"
            rows.insert(
                index,
                [_make_button(f"{marker} {label}", f"{action}:{item.id}:{preset}")],
            )
    return text, InlineKeyboardMarkup(rows)


def make_unsubscribe(item: Subscription) -> tuple[str, InlineKeyboardMarkup]:
    return (
        f"Unsubscribe from <b>{clean(item.name)}</b>?",
        InlineKeyboardMarkup(
            [
                [
                    _make_button("Unsubscribe", f"delete:{item.id}"),
                    _make_button("Cancel", f"manage:{item.id}"),
                ]
            ]
        ),
    )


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

    rows = [buttons]
    if playlist and kind == "playlist" and not track:
        rows.append([_make_button("🔔 Subscribe + download", f"{BOTH}:{playlist.id}")])
    rows.append([_make_button("✖️ Cancel", CANCEL)])
    return InlineKeyboardMarkup(rows)


def make_download_keyboard(link: Link) -> InlineKeyboardMarkup:
    return InlineKeyboardMarkup.from_button(_make_download_button("⬇️ Download", link))


def _is_playlist_url(url: str) -> bool:
    # Only a plain HTTPS playlist route, never credentials, queries or tokens.
    if len(url) > 1024 or not re.fullmatch(r"https://[A-Za-z0-9._:/#-]+", url):
        return False
    try:
        parts = urlsplit(url)
        _ = parts.port
    except ValueError:
        return False
    return bool(
        parts.hostname
        and parts.path.endswith("/app/")
        and ".." not in parts.path
        and re.fullmatch(r"/playlist/[a-zA-Z0-9_-]+/show", parts.fragment)
    )


def make_result_keyboard(
    job: Job, features: frozenset[str], show_links: bool
) -> InlineKeyboardMarkup | None:
    buttons = []
    if (
        "job_retry" in features
        and job.retryable_tracks > 0
        and JOB_ID.fullmatch(job.id)
    ):
        buttons.append(
            [
                _make_button(
                    f"🔁 Retry failed ({job.retryable_tracks})", f"{RETRY}:{job.id}"
                )
            ]
        )
    imported = job.library_import
    if (
        show_links
        and "library_import_status" in features
        and imported
        and imported.status == "verified"
        and imported.url
        and _is_playlist_url(imported.url)
    ):
        buttons.append([InlineKeyboardButton("Open in Navidrome", url=imported.url)])
    return InlineKeyboardMarkup(buttons) if buttons else None


def make_stop_keyboard(job_id: str) -> InlineKeyboardMarkup | None:
    if not JOB_ID.fullmatch(job_id):
        return None

    return InlineKeyboardMarkup.from_button(_make_button("⏹ Stop", f"{STOP}:{job_id}"))


def _make_button(text: str, data: str) -> InlineKeyboardButton:
    return InlineKeyboardButton(text, callback_data=data)


def _make_download_button(text: str, link: Link) -> InlineKeyboardButton:
    return _make_button(text, f"{DOWNLOAD}:{link.kind}:{link.id}")
