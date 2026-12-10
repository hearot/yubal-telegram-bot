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
from telegram.constants import ParseMode
from telegram.error import BadRequest, Forbidden, RetryAfter, TelegramError

from yubal_telegram_bot import cards
from yubal_telegram_bot.yubal import Job, Yubal, YubalError

POLL_INTERVAL = 3  # in seconds
MAX_POLL_INTERVAL = 60  # in seconds, when Yubal cannot be reached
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
            link_preview_options=preview or message.link_preview_options,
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
    shown: str | None = None  # What it says.
    is_final: bool = False
    next_edit: float = 0

    def update(self, job: Job | None) -> None:
        if job:
            self.status = cards.make_status(job)
            self.is_final = job.is_final
        else:
            self.status = cards.LOST_TEXT
            self.is_final = True


class Follower:
    """Follow downloads by asking Yubal about them, as long as there are any."""

    def __init__(self, yubal: Yubal) -> None:
        self.yubal = yubal
        self.followed: dict[Key, Followed] = {}
        self.failures = 0  # How many times in a row Yubal could not be reached.
        self.next_edit = 0.0  # Telegram may ask to slow down.
        self.task: asyncio.Task[None] | None = None

    async def follow(
        self, message: Message, job_id: str, status: str = cards.QUEUED_TEXT
    ) -> None:
        """Keep a card up to date with a download."""
        header = cards.get_header(message.text_html)
        entry = Followed(message, job_id, header, status)
        self.followed[get_key(message)] = entry

        if not self.task or self.task.done():
            self.task = asyncio.create_task(self._run())

        await self._show(entry)

    async def close(self) -> None:
        """Stop following downloads."""
        if self.task:
            self.task.cancel()

    async def refresh(self) -> None:
        """Ask Yubal about the downloads, then update the messages."""
        # What is followed from now on might be missing from the answer of Yubal.
        entries = [entry for entry in self.followed.values() if not entry.is_final]

        if entries:
            try:
                jobs = {job.id: job for job in await self.yubal.get_jobs()}
            except YubalError as error:
                self.failures += 1
                if self.failures == 1:
                    logger.warning("The downloads cannot be followed: %s", error)
            else:
                self.failures = 0
                for entry in entries:
                    entry.update(jobs.get(entry.job_id))

        for entry in list(self.followed.values()):
            await self._show(entry)

    async def _run(self) -> None:
        while self.followed:
            await asyncio.sleep(
                min(POLL_INTERVAL * 2 ** min(self.failures, 10), MAX_POLL_INTERVAL)
            )
            try:
                await self.refresh()
            except Exception:
                logger.exception("The downloads cannot be followed.")

    async def _show(self, entry: Followed) -> None:
        """Update a message, unless it is too early to edit it again."""
        still_there = True

        if entry.status != entry.shown:
            now = time.monotonic()
            if now < max(entry.next_edit, self.next_edit):
                return

            status, is_final = entry.status, entry.is_final
            entry.next_edit = now + EDIT_INTERVAL

            try:
                still_there = await edit(
                    entry.message,
                    cards.add_status(entry.header, status),
                    None if is_final else cards.make_stop_keyboard(entry.job_id),
                )
            except RetryAfter as error:
                delay = error.retry_after
                if isinstance(delay, timedelta):
                    delay = delay.total_seconds()
                self.next_edit = time.monotonic() + delay
                return
            except TelegramError:  # It may be a temporary problem of the network.
                return

            entry.shown = status

        is_done = entry.is_final and entry.shown == entry.status
        if is_done or not still_there:
            self.followed.pop(get_key(entry.message), None)
