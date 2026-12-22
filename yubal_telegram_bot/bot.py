# This file is a part of yubal-telegram-bot
#
# Copyright (c) 2026 Hearot
# SPDX-License-Identifier: MIT

"""Handle the messages sent to the bot and the taps on its buttons."""

import asyncio
import logging
import sys
from collections.abc import Iterable
from contextlib import suppress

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
from yubal_telegram_bot.yubal import (
    SMART_PRESETS,
    SUBSCRIPTION_ID,
    Server,
    Yubal,
    YubalError,
)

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
        if text:
            # Allow for surrogate pairs and discard only an incomplete final pair.
            text = text.encode("utf-16-le")[:400].decode("utf-16-le", errors="ignore")
        await query.answer(text, show_alert=bool(text))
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
        *,
        admin_users: frozenset[int] = frozenset(),
        show_navidrome_links: bool = False,
    ) -> None:
        self.yubal = yubal
        self.allowed_users = allowed_users
        self.reply_to_strangers = reply_to_strangers
        self.allow_groups = allow_groups
        self.admin_users = allowed_users & admin_users
        self.follower = Follower(yubal, show_navidrome_links)
        # The cards whose download was started, so that it is not started twice.
        self.started: set[Key] = set()
        self.retrying: set[str] = set()
        self.preset_lock = asyncio.Lock()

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

        if self.admin_users:
            admin = private & filters.User(user_id=self.admin_users)
            application.add_handlers(
                [
                    CommandHandler("subscriptions", self.subscriptions, admin),
                    CommandHandler("subscribe", self.subscribe, admin),
                    CommandHandler("sync", self.sync, admin),
                    CommandHandler("rescan", self.rescan, admin),
                    CommandHandler("clear", self.clear, admin),
                    CommandHandler("stopall", self.stop_all, admin),
                ]
            )

        application.add_handlers(
            [
                CommandHandler(["start", "help"], self.help, served),
                CommandHandler("queue", self.queue, served),
                CommandHandler("retry", self.retry, served),
                CommandHandler("status", self.status, served),
                CommandHandler("library", self.library, served),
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
        text = cards.HELP_TEXT
        if (
            update.message.chat.type == ChatType.PRIVATE
            and update.effective_user.id in self.admin_users
        ):
            text += cards.ADMIN_HELP
        await update.message.reply_html(text, link_preview_options=NO_PREVIEW)

    async def queue(self, update: Update, _: ContextTypes.DEFAULT_TYPE) -> None:
        """List the downloads."""
        try:
            text = cards.make_queue(await self.yubal.get_jobs())
        except YubalError as error:
            text = cards.make_error(error)

        await update.message.reply_html(text, link_preview_options=NO_PREVIEW)

    async def retry(self, update: Update, context: ContextTypes.DEFAULT_TYPE) -> None:
        if context.args:
            if len(context.args) == 1 and cards.JOB_ID.fullmatch(context.args[0]):
                await self._retry(update.message, context.args[0])
            else:
                await update.message.reply_text(
                    "Send /retry or /retry followed by a job ID."
                )
            return
        keyboard = None
        try:
            await self.yubal.require("job_retry")
            text, keyboard = cards.make_retries(await self.yubal.get_jobs())
        except YubalError as error:
            text = cards.make_error(error)
        await update.message.reply_html(
            text, reply_markup=keyboard, link_preview_options=NO_PREVIEW
        )

    async def _retry(self, message: Message, job_id: str) -> None:
        if job_id in self.retrying:
            return
        self.retrying.add(job_id)
        try:
            new_id = await self.yubal.retry_job(job_id)
            card = await message.reply_text(
                "🔁 Retrying failed tracks", link_preview_options=NO_PREVIEW
            )
            await self.follower.follow(card, new_id)
        except YubalError as error:
            await message.reply_html(
                cards.make_error(error), link_preview_options=NO_PREVIEW
            )
        finally:
            self.retrying.discard(job_id)

    async def status(self, update: Update, _: ContextTypes.DEFAULT_TYPE) -> None:
        try:
            await self.yubal.check_health()
            server = await self.yubal.identify()
            library = None
            if "library_import_status" in server.features and (
                not server.needs_key or server.is_key_accepted
            ):
                # Health remains useful even when the optional scan service fails.
                with suppress(YubalError):
                    library = await self.yubal.library_status()
            text = cards.make_server_status(server, library)
        except YubalError as error:
            text = cards.make_error(error)
        await update.message.reply_html(text, link_preview_options=NO_PREVIEW)

    async def library(self, update: Update, _: ContextTypes.DEFAULT_TYPE) -> None:
        try:
            text = cards.make_library(await self.yubal.library_stats())
        except YubalError as error:
            text = cards.make_error(error)
        await update.message.reply_html(text, link_preview_options=NO_PREVIEW)

    async def subscribe(
        self, update: Update, context: ContextTypes.DEFAULT_TYPE
    ) -> None:
        args = context.args or []
        try:
            target = parse(args[0]) if args else None
            if (
                not target
                or not target.playlist
                or not all(p in SMART_PRESETS for p in args[1:])
            ):
                raise YubalError(
                    "Send /subscribe with a playlist URL and optional presets "
                    "(never_played, favorites, rediscover)."
                )
            presets = tuple(dict.fromkeys(args[1:]))
            text = await self._create_subscription(target.playlist, presets)
        except (YubalError, UnsupportedLink) as error:
            text = cards.make_error(error)
        await update.message.reply_html(text, link_preview_options=NO_PREVIEW)

    async def subscriptions(self, update: Update, _: ContextTypes.DEFAULT_TYPE) -> None:
        keyboard = None
        try:
            text, keyboard = cards.make_subscriptions(await self.yubal.subscriptions())
        except YubalError as error:
            text = cards.make_error(error)
        await update.message.reply_html(
            text, reply_markup=keyboard, link_preview_options=NO_PREVIEW
        )

    async def sync(self, update: Update, _: ContextTypes.DEFAULT_TYPE) -> None:
        try:
            jobs = await self.yubal.sync()
            text = f"🔄 Queued {cards.count_downloads(len(jobs))}. Check /queue for progress."
        except YubalError as error:
            text = cards.make_error(error)
        await update.message.reply_html(text, link_preview_options=NO_PREVIEW)

    async def _manage(
        self, message: Message, action: str, id_: str, preset: str = ""
    ) -> None:
        server = self.yubal.server
        smart = bool(server and "smart_playlists" in server.features)
        try:
            match action:
                case "subs":
                    panel = cards.make_subscriptions(
                        await self.yubal.subscriptions(), int(id_)
                    )
                case "manage":
                    panel = cards.make_subscription(
                        await self.yubal.get_subscription(id_), smart
                    )
                case "add" | "drop" if preset:
                    # PATCH replaces the whole list, so serialize the read and write.
                    async with self.preset_lock:
                        item = await self.yubal.set_preset(id_, preset, action == "add")
                        panel = cards.make_subscription(item, True)
                case "pause" | "resume":
                    item = await self.yubal.set_enabled(id_, action == "resume")
                    panel = cards.make_subscription(item, smart)
                case "sync":
                    ids = await self.yubal.sync(id_)
                    if not ids:
                        raise YubalError("No download was queued.")
                    card = await message.reply_text(
                        "🔄 Subscription sync", link_preview_options=NO_PREVIEW
                    )
                    await self.follower.follow(card, ids[0])
                    return
                case "remove":
                    panel = cards.make_unsubscribe(
                        await self.yubal.get_subscription(id_)
                    )
                case "delete":
                    await self.yubal.unsubscribe(id_)
                    panel = ("Unsubscribed. See /subscriptions.", None)
                case _:
                    return
        except YubalError as error:
            panel = (cards.make_error(error), message.reply_markup)
        await edit(message, *panel, preview=NO_PREVIEW)

    async def rescan(self, update: Update, _: ContextTypes.DEFAULT_TYPE) -> None:
        try:
            await self.yubal.rescan()
            text = "🔄 Library scan requested. Check /status for progress."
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

        admin = (
            message.chat.type == ChatType.PRIVATE
            and query.from_user.id in self.admin_users
        )
        data = query.data or ""
        if not data.startswith(f"{cards.STOP}:"):  # It may show an error.
            await answer(query)

        match data.split(":"):
            case [cards.DOWNLOAD, kind, id_] if link := make_link(kind, id_):
                await self._download(message, link)
            case [cards.BOTH, id_] if link := make_link(PLAYLIST, id_):
                await self._download(message, link, subscribe=True)
            case [cards.SUBSCRIBE, id_] if link := make_link(PLAYLIST, id_):
                await self._subscribe(message, link)
            case [cards.SHOW, id_] if link := make_link(PLAYLIST, id_):
                await self._show(message, link)
            case [cards.RETRY, job_id] if cards.JOB_ID.fullmatch(job_id):
                await self._retry(message, job_id)
            case [cards.STOP, job_id] if cards.JOB_ID.fullmatch(job_id):
                await self._stop(query, message, job_id)
            case ["add" | "drop" as action, id_, preset] if (
                admin and SUBSCRIPTION_ID.fullmatch(id_) and preset in SMART_PRESETS
            ):
                await self._manage(message, action, id_, preset)
            case ["subs", page] if (
                admin and page.isascii() and page.isdigit() and len(page) <= 6
            ):
                await self._manage(message, "subs", page)
            case [action, id_] if (
                admin and action != "subs" and SUBSCRIPTION_ID.fullmatch(id_)
            ):
                await self._manage(message, action, id_)
            case [cards.STOP_ALL] if admin:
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

    async def _download(
        self, message: Message, link: Link, *, subscribe: bool = False
    ) -> None:
        key = get_key(message)
        if key in self.started:
            return
        self.started.add(key)
        note = ""
        try:
            if subscribe:
                note = await self._create_subscription(link)
            job_id = await self.yubal.create_job(link.url)
        except YubalError as error:
            self.started.discard(key)
            text = cards.make_error(error)
            keyboard = message.reply_markup
            if note:
                text = f"{note}\n{text}"
                keyboard = cards.make_download_keyboard(link)
            await self._set_status(message, text, keyboard)
            return

        await self.follower.follow(message, job_id, note=note)

    async def _create_subscription(
        self, link: Link, presets: tuple[str, ...] = ()
    ) -> str:
        try:
            await self.yubal.subscribe(link.url, presets)
        except YubalError as error:
            if error.code != "subscription_conflict":
                raise
            return cards.ALREADY_SUBSCRIBED_TEXT
        return cards.SUBSCRIBED_TEXT

    async def _subscribe(self, message: Message, link: Link) -> None:
        try:
            status = await self._create_subscription(link)
        except YubalError as error:
            await self._set_status(
                message, cards.make_error(error), message.reply_markup
            )
            return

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
        admin_users=config.admin_users,
        show_navidrome_links=config.show_navidrome_links,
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
