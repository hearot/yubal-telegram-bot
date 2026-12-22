# This file is a part of yubal-telegram-bot
#
# Copyright (c) 2026 Hearot
# SPDX-License-Identifier: MIT

"""Keep the messages about the downloads up to date.

Which message is about which download is only known in memory: after a restart of the
bot, a message is not updated anymore, unless its Stop button is tapped.
"""

import asyncio
import logging
import time
from dataclasses import dataclass
from datetime import timedelta

from telegram import InlineKeyboardMarkup, LinkPreviewOptions, Message
from telegram.constants import ChatType, ParseMode
from telegram.error import BadRequest, Forbidden, RetryAfter, TelegramError

from yubal_telegram_bot import cards
from yubal_telegram_bot.yubal import Job, Yubal, YubalError

POLL_INTERVAL = 3  # in seconds
MAX_POLL_INTERVAL = 60  # in seconds, when Yubal cannot be reached
IMPORT_TIMEOUT = 300  # in seconds, after Yubal reports a terminal job
EDIT_INTERVAL = 5  # in seconds, for each message

logger = logging.getLogger("yubal-telegram-bot")

Key = tuple[int, int]


def get_key(message: Message) -> Key:
    """Identify a message."""
    return message.chat_id, message.message_id


async def edit(
    message: Message,
    text: str,
    keyboard: InlineKeyboardMarkup | None = None,
    preview: LinkPreviewOptions | None = None,
) -> bool:
    """Edit a message, then return whether there is still a message to edit."""
    try:
        await message.edit_text(
            text,
            parse_mode=ParseMode.HTML,
            reply_markup=keyboard,
            link_preview_options=preview
            or message.link_preview_options
            or LinkPreviewOptions(is_disabled=True),
        )
    except BadRequest as error:
        if "not modified" not in error.message:
            logger.warning("A message cannot be edited: %s", error.message)
            return False
    except Forbidden:  # The user blocked the bot.
        return False

    return True


@dataclass
class Followed:
    """A message about a download."""

    message: Message
    job_id: str
    header: str
    status: str  # What the message should say.
    shown: tuple[str, InlineKeyboardMarkup | None] | None = None
    keyboard: InlineKeyboardMarkup | None = None
    import_deadline: float | None = None
    revision: int = 0
    is_final: bool = False
    next_edit: float = 0

    def update(
        self, job: Job | None, features: frozenset[str], show_links: bool
    ) -> None:
        self.revision += 1
        if job is None:
            if self.import_deadline is None:
                self.status = cards.LOST_TEXT
                self.keyboard = None
            self.is_final = True
            return
        self.status = cards.make_status(job)
        if job.is_final:
            self.keyboard = cards.make_result_keyboard(
                job, features, show_links and self.message.chat.type == ChatType.PRIVATE
            )
            if job.library_import and job.library_import.status in (
                "pending",
                "scanning",
                "failed",  # The worker keeps failed changes pending for another scan.
            ):
                if self.import_deadline is None:
                    self.import_deadline = time.monotonic() + IMPORT_TIMEOUT
            else:
                self.is_final = True


class Follower:
    """Follow downloads by asking Yubal about them, as long as there are any."""

    def __init__(self, yubal: Yubal, show_links: bool = False) -> None:
        self.yubal = yubal
        self.show_links = show_links
        self.followed: dict[Key, Followed] = {}
        self.failures = 0  # How many times in a row Yubal could not be reached.
        self.next_edit = 0.0  # Telegram may ask to slow down.
        self.task: asyncio.Task[None] | None = None

    async def follow(
        self,
        message: Message,
        job_id: str,
        status: str = cards.QUEUED_TEXT,
        *,
        note: str = "",
    ) -> None:
        """Keep a card up to date with a download."""
        header = cards.get_header(message.text_html)
        if note:
            header += f"\n{note}"
        entry = Followed(message, job_id, header, status)
        entry.keyboard = cards.make_stop_keyboard(job_id)
        self.followed[get_key(message)] = entry

        if not self.task or self.task.done():
            self.task = asyncio.create_task(self._run())

        await self._show(entry)

    async def close(self) -> None:
        """Stop following downloads."""
        if self.task:
            self.task.cancel()
            await asyncio.gather(self.task, return_exceptions=True)

    async def refresh(self) -> None:
        """Ask Yubal about the downloads, then update the messages."""
        # What is followed from now on might be missing from the answer of Yubal.
        entries = [
            (entry, entry.revision)
            for entry in self.followed.values()
            if not entry.is_final
        ]

        if entries:
            try:
                jobs = {job.id: job for job in await self.yubal.get_jobs()}
            except YubalError as error:
                self.failures += 1
                if self.failures == 1:
                    logger.warning("The downloads cannot be followed: %s", error)
            else:
                self.failures = 0
                for entry, revision in entries:
                    if entry.revision == revision and not entry.is_final:
                        self._update(entry, jobs.get(entry.job_id))

        for entry in list(self.followed.values()):
            await self._show(entry)

    def _update(self, entry: Followed, job: Job | None) -> None:
        server = self.yubal.server
        entry.update(job, server.features if server else frozenset(), self.show_links)

    async def _listen(self) -> None:
        # Coalesce bursts in memory. Only the timer sends edits to Telegram.
        try:
            async for changes in self.yubal.job_events():
                self.failures = 0
                for entry in self.followed.values():
                    if not entry.is_final and entry.job_id in changes:
                        self._update(entry, changes[entry.job_id])
        except YubalError:
            logger.debug("Job stream unavailable. Using snapshots.")

    async def _run(self) -> None:
        stream = None
        reconnect = reconcile = 0.0
        try:
            while self.followed:
                await asyncio.sleep(
                    min(POLL_INTERVAL * 2 ** min(self.failures, 10), MAX_POLL_INTERVAL)
                )
                now = time.monotonic()
                if stream and stream.done():
                    stream.result()
                    stream = None
                    reconnect = now + MAX_POLL_INTERVAL
                if stream is None and now >= reconnect:
                    stream = asyncio.create_task(self._listen())
                    reconcile = now + MAX_POLL_INTERVAL
                try:
                    # Even a healthy stream can drop events under load.
                    if stream is None or now >= reconcile:
                        await self.refresh()
                        reconcile = now + MAX_POLL_INTERVAL
                    else:
                        for entry in list(self.followed.values()):
                            await self._show(entry)
                except Exception:
                    logger.exception("The downloads cannot be followed.")
        finally:
            # A new card can arrive while a quiet connection is closing.
            if not self.followed:
                self.task = None
            if stream:
                stream.cancel()
                await asyncio.gather(stream, return_exceptions=True)

    async def _show(self, entry: Followed) -> None:
        """Update a message, unless it is too early to edit it again."""
        still_there = True

        now = time.monotonic()
        if (
            entry.import_deadline is not None
            and not entry.is_final
            and now >= entry.import_deadline
        ):
            entry.is_final = True
            entry.status += "\nNo further import updates. Check /status."
        if (entry.status, entry.keyboard) != entry.shown:
            if now < max(entry.next_edit, self.next_edit):
                return

            status, keyboard = entry.status, entry.keyboard
            entry.next_edit = now + EDIT_INTERVAL

            try:
                still_there = await edit(
                    entry.message,
                    cards.add_status(entry.header, status),
                    keyboard,
                )
            except RetryAfter as error:
                delay = error.retry_after
                if isinstance(delay, timedelta):
                    delay = delay.total_seconds()
                self.next_edit = time.monotonic() + delay
                return
            except TelegramError:  # It may be a temporary problem of the network.
                return

            entry.shown = (status, keyboard)

        is_done = entry.is_final and entry.shown == (entry.status, entry.keyboard)
        if is_done or not still_there:
            self.followed.pop(get_key(entry.message), None)
