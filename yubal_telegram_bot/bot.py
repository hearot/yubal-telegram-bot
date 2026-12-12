# This file is a part of yubal-telegram-bot
#
# Copyright (c) 2026 Hearot
# SPDX-License-Identifier: MIT

"""Handle the messages sent to the bot and the taps on its buttons."""

import asyncio
import logging
import sys
from collections.abc import Iterable

import telegram
from telegram import (
    CallbackQuery,
    Chat,
    InlineKeyboardMarkup,
    LinkPreviewOptions,
    Message,
    MessageEntity,
    Update,
)
from telegram.constants import ChatAction, ChatType
from telegram.error import BadRequest, InvalidToken, TelegramError
from telegram.ext import (
    Application,
    CallbackQueryHandler,
    CommandHandler,
    ContextTypes,
    MessageHandler,
    filters,
)

from yubal_telegram_bot import cards
from yubal_telegram_bot.config import PHOTO_DEFAULT, Config, parse_config
from yubal_telegram_bot.follower import Follower, Key, edit, get_key
from yubal_telegram_bot.links import (
    PLAYLIST,
    Link,
    Target,
    UnsupportedLink,
    make_link,
    parse,
)
from yubal_telegram_bot.setup_bot import set_up
from yubal_telegram_bot.yubal import Server, Yubal, YubalError

MAX_LINKS = 10  # for each message

NO_PREVIEW = LinkPreviewOptions(is_disabled=True)
URL_ENTITIES = [MessageEntity.URL, MessageEntity.TEXT_LINK]

logger = logging.getLogger("yubal-telegram-bot")


class RedactingFormatter(logging.Formatter):
    """Hide the secrets, which may be in URLs and in the messages of exceptions."""

    def __init__(self, fmt: str, secrets: Iterable[str]) -> None:
        super().__init__(fmt)
        self.secrets = secrets

    def format(self, record: logging.LogRecord) -> str:
        text = super().format(record)

        for secret in self.secrets:
            text = text.replace(secret, "<secret>")

        return text


def find_links(message: Message) -> tuple[list[Target], list[str]]:
    """Find the distinct links in a message, and the problems with the other ones."""
    entities = {}
    if message.text:
        entities = message.parse_entities(URL_ENTITIES)
    elif message.caption:
        entities = message.parse_caption_entities(URL_ENTITIES)

    # Dictionaries are used as ordered sets.
    targets: dict[Target, None] = {}
    problems: dict[str, None] = {}

    for entity, text in entities.items():
        try:
            target = parse(entity.url or text)
        except UnsupportedLink as error:
            problems[str(error)] = None
        else:
            if target:
                targets[target] = None

    return list(targets), list(problems)


async def answer(query: CallbackQuery, text: str | None = None) -> None:
    """Acknowledge a tap on a button, showing a text if there is any."""
    try:
        await query.answer(text and text[:200], show_alert=bool(text))
    except BadRequest:  # It was tapped too long ago.
        pass


class Bot:
    """Answer the allowed users using Yubal."""

    def __init__(
        self,
        yubal: Yubal,
        allowed_users: frozenset[int],
        reply_to_strangers: bool = False,
        allow_groups: bool = False,
    ) -> None:
        self.yubal = yubal
        self.allowed_users = allowed_users
        self.reply_to_strangers = reply_to_strangers
        self.allow_groups = allow_groups
        self.follower = Follower(yubal)
        # The cards whose download was started, so that it is not started twice.
        self.started: set[Key] = set()

    def add_handlers(self, application: Application) -> None:
        """Register the handlers of the bot.

        Unless it is set to reply to strangers, the bot looks unused to them.
        """
        private = filters.ChatType.PRIVATE & filters.UpdateType.MESSAGE
        allowed = filters.User(user_id=self.allowed_users)
        served = private & allowed

        if self.allow_groups:
            # Either the whole group is allowed or the single user is.
            group = filters.ChatType.GROUPS & filters.UpdateType.MESSAGE
            served |= group & (filters.Chat(chat_id=self.allowed_users) | allowed)

        if self.reply_to_strangers:
            application.add_handler(
                CommandHandler("start", self.greet_stranger, private & ~allowed)
            )

        application.add_handlers(
            [
                CommandHandler(["start", "help"], self.help, served),
                CommandHandler("queue", self.queue, served),
                CommandHandler("clear", self.clear, served),
                CommandHandler("stopall", self.stop_all, served),
                MessageHandler(
                    served & ~filters.COMMAND & ~filters.StatusUpdate.ALL,
                    self.message,
                ),
                CallbackQueryHandler(self.button),
            ]
        )

    async def post_init(self, application: Application) -> None:
        """Check whether Yubal works."""
        if not self.allow_groups and any(id_ < 0 for id_ in self.allowed_users):
            logger.warning("The allowed groups are ignored: set ALLOW_GROUPS, too.")

        try:
            await self.yubal.check_health()
            server = await self.yubal.identify()
        except YubalError as error:
            logger.warning("Yubal does not work, at least for now: %s", error)
        else:
            self._log_server(server)

        logger.info("Running as @%s.", application.bot.username)

    def _log_server(self, server: Server) -> None:
        """Tell whether the bot is going to be let in by Yubal."""
        if not server.is_sec:
            logger.info("Connected to Yubal.")
            if self.yubal.has_key:
                logger.warning(
                    "The API key is of no use: this is Yubal, not yubal-sec."
                )
            return

        name = f"yubal-sec {server.version}" if server.version else "yubal-sec"

        if not server.needs_key:
            logger.info("Connected to %s, which asks for no API key.", name)
        elif server.is_key_accepted:
            logger.info("Connected to %s with the API key.", name)
        elif self.yubal.has_key:
            logger.warning(
                "%s refused the API key: create a new one in its web interface, "
                "then set YUBAL_API_KEY.",
                name,
            )
        else:
            logger.warning(
                "%s asks for an API key: create one in its web interface, then "
                "set YUBAL_API_KEY.",
                name,
            )

    async def post_stop(self, _: Application) -> None:
        """Clean up."""
        await self.follower.close()
        await self.yubal.close()

    async def greet_stranger(
        self, update: Update, _: ContextTypes.DEFAULT_TYPE
    ) -> None:
        """Tell people their ID, so that the owner of the bot can allow them."""
        await update.message.reply_html(
            cards.STRANGER_TEXT.format(id=update.effective_user.id)
        )

    async def help(self, update: Update, _: ContextTypes.DEFAULT_TYPE) -> None:
        """Explain how to use the bot."""
        await update.message.reply_html(
            cards.HELP_TEXT, link_preview_options=NO_PREVIEW
        )

    async def queue(self, update: Update, _: ContextTypes.DEFAULT_TYPE) -> None:
        """List the downloads."""
        try:
            text = cards.make_queue(await self.yubal.get_jobs())
        except YubalError as error:
            text = cards.make_error(error)

        await update.message.reply_html(text, link_preview_options=NO_PREVIEW)

    async def clear(self, update: Update, _: ContextTypes.DEFAULT_TYPE) -> None:
        """Remove the downloads that ended from the list."""
        # Otherwise, the cards of the ones that have just ended would not know how.
        await self.follower.refresh()

        try:
            text = cards.make_cleared(await self.yubal.clear_jobs())
        except YubalError as error:
            text = cards.make_error(error)

        await update.message.reply_html(text)

    async def stop_all(self, update: Update, _: ContextTypes.DEFAULT_TYPE) -> None:
        """Ask whether to stop all the downloads."""
        keyboard = None

        try:
            jobs = await self.yubal.get_jobs()
        except YubalError as error:
            text = cards.make_error(error)
        else:
            count = sum(not job.is_final for job in jobs)
            text, keyboard = cards.make_stop_all(count)

        await update.message.reply_html(text, reply_markup=keyboard)

    async def message(self, update: Update, _: ContextTypes.DEFAULT_TYPE) -> None:
        """Send a card for each of the links in a message."""
        message = update.message
        targets, problems = find_links(message)

        for target in targets[:MAX_LINKS]:
            await message.reply_chat_action(ChatAction.TYPING)
            text, keyboard = await self._make_card(target)
            await message.reply_html(
                text,
                reply_markup=keyboard,
                link_preview_options=cards.make_preview(
                    target.track or target.playlist
                ),
            )

        if len(targets) > MAX_LINKS:
            problems.append(cards.TOO_MANY_TEXT.format(max=MAX_LINKS))

        if problems:
            await message.reply_text("\n".join(f"⚠️ {text}" for text in problems))
        elif not targets and message.chat.type == ChatType.PRIVATE:
            await message.reply_text(cards.HINT_TEXT)

    async def button(self, update: Update, _: ContextTypes.DEFAULT_TYPE) -> None:
        """Do what a button says."""
        query = update.callback_query

        message = query.message

        # The data of a button can be forged.
        if not self._is_allowed(query.from_user.id, message and message.chat):
            return

        if not isinstance(message, Message) or not message.text:
            await answer(query, cards.EXPIRED_TEXT)
            return

        data = query.data or ""
        if not data.startswith(f"{cards.STOP}:"):  # It may show an error.
            await answer(query)

        match data.split(":"):
            case [cards.DOWNLOAD, kind, id_] if link := make_link(kind, id_):
                await self._download(message, link)
            case [cards.SUBSCRIBE, id_] if link := make_link(PLAYLIST, id_):
                await self._subscribe(message, link)
            case [cards.SHOW, id_] if link := make_link(PLAYLIST, id_):
                await self._show(message, link)
            case [cards.STOP, job_id] if cards.JOB_ID.fullmatch(job_id):
                await self._stop(query, message, job_id)
            case [cards.STOP_ALL]:
                await self._stop_all(message)
            case [cards.CANCEL]:
                await self._set_status(message, cards.CANCELLED_TEXT)

    def _is_allowed(self, user_id: int, chat: Chat | None) -> bool:
        if chat and chat.type != ChatType.PRIVATE:
            if not self.allow_groups:
                return False
            if chat.id in self.allowed_users:
                return True

        return user_id in self.allowed_users

    async def _make_card(
        self, target: Target
    ) -> tuple[str, InlineKeyboardMarkup | None]:
        link = target.track or target.playlist

        try:
            info = await self.yubal.get_info(link.url)
        except YubalError as error:
            text = cards.make_error_card(link, error)
            return text, cards.make_keyboard(target, None)

        return cards.make_card(link, info), cards.make_keyboard(target, info.kind)

    async def _set_status(
        self,
        message: Message,
        status: str,
        keyboard: InlineKeyboardMarkup | None = None,
    ) -> None:
        # Otherwise, a late answer would hide the progress of the download.
        if get_key(message) not in self.started:
            header = cards.get_header(message.text_html)
            await edit(message, cards.add_status(header, status), keyboard)

    async def _download(self, message: Message, link: Link) -> None:
        key = get_key(message)
        if key in self.started:
            return
        self.started.add(key)

        try:
            job_id = await self.yubal.create_job(link.url)
        except YubalError as error:
            self.started.discard(key)
            await self._set_status(
                message, cards.make_error(error), message.reply_markup
            )
            return

        await self.follower.follow(message, job_id)

    async def _subscribe(self, message: Message, link: Link) -> None:
        try:
            await self.yubal.subscribe(link.url)
        except YubalError as error:
            if error.code != "subscription_conflict":
                await self._set_status(
                    message, cards.make_error(error), message.reply_markup
                )
                return
            status = cards.ALREADY_SUBSCRIBED_TEXT
        else:
            status = cards.SUBSCRIBED_TEXT

        await self._set_status(message, status, cards.make_download_keyboard(link))

    async def _show(self, message: Message, link: Link) -> None:
        """Turn the card of a track into the one of its playlist."""
        try:
            info = await self.yubal.get_info(link.url)
        except YubalError as error:
            await self._set_status(
                message, cards.make_error(error), message.reply_markup
            )
            return

        if get_key(message) not in self.started:
            await edit(
                message,
                cards.make_card(link, info),
                cards.make_keyboard(Target(None, link), info.kind),
                cards.make_preview(link),
            )

    async def _stop(self, query: CallbackQuery, message: Message, job_id: str) -> None:
        try:
            await self.yubal.cancel_job(job_id)
        except YubalError as error:
            # If it has already ended, the message is going to say how.
            if error.code not in ("job_not_found", "job_conflict"):
                await answer(query, f"⚠️ {error}")
                return

        await answer(query)

        if get_key(message) not in self.follower.followed:
            await self.follower.follow(message, job_id, cards.STOPPING_TEXT)

    async def _stop_all(self, message: Message) -> None:
        try:
            jobs = await self.yubal.get_jobs()
            count = 0

            # From the newest one: otherwise, Yubal would start the next one each time.
            for job in reversed(jobs):
                if job.is_final:
                    continue
                try:
                    await self.yubal.cancel_job(job.id)
                except YubalError as error:
                    if error.code not in ("job_not_found", "job_conflict"):
                        raise
                else:
                    count += 1
        except YubalError as error:
            await self._set_status(
                message, cards.make_error(error), message.reply_markup
            )
            return

        await self._set_status(message, cards.make_stopped(count))


async def run_setup(config: Config) -> bool:
    """Set up the bot on Telegram, then return whether everything went well."""
    # Yubal is only asked which logo suits it.
    yubal = None

    if config.bot_photo == PHOTO_DEFAULT:
        yubal = Yubal(config.yubal_url, config.yubal_auth, api_key=config.yubal_api_key)

    try:
        async with telegram.Bot(config.token) as bot:
            return await set_up(bot, config, yubal)
    finally:
        if yubal:
            await yubal.close()


def main() -> None:
    """Start the bot."""
    config = parse_config()

    handler = logging.StreamHandler()
    handler.setFormatter(
        RedactingFormatter(
            "%(asctime)s - %(name)s - %(levelname)s - %(message)s", config.secrets
        )
    )
    logging.basicConfig(handlers=[handler], level=logging.INFO)
    # httpx logs each request.
    logging.getLogger("httpx").setLevel(logging.WARNING)

    if config.setup_bot:
        try:
            is_successful = asyncio.run(run_setup(config))
        except InvalidToken:
            sys.exit("The bot token was rejected by Telegram.")
        except TelegramError as error:
            logger.error("Telegram cannot be used: %s", error)
            is_successful = False
        sys.exit(0 if is_successful else 1)

    bot = Bot(
        Yubal(config.yubal_url, config.yubal_auth, api_key=config.yubal_api_key),
        config.allowed_users,
        config.reply_to_strangers,
        config.allow_groups,
    )
    application = (
        Application.builder()
        .token(config.token)
        .concurrent_updates(True)
        .post_init(bot.post_init)
        .post_stop(bot.post_stop)
        .build()
    )
    bot.add_handlers(application)

    try:
        application.run_polling(
            allowed_updates=[Update.MESSAGE, Update.CALLBACK_QUERY],
            bootstrap_retries=-1,  # Wait for the network to be available.
        )
    except InvalidToken:
        # Its traceback, which contains the token, would be printed otherwise.
        sys.exit("The bot token was rejected by Telegram.")
