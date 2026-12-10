# This file is a part of yubal-telegram-bot
#
# Copyright (c) 2026 Hearot
# SPDX-License-Identifier: MIT

"""Set up the profile of the bot on Telegram, as it could be done with @BotFather."""

import logging
from pathlib import Path

from telegram import Bot, BotCommandScopeChat, InputProfilePhotoStatic
from telegram.error import BadRequest, Forbidden, TelegramError

from yubal_telegram_bot.config import Config

COMMANDS = [
    ("queue", "Show the downloads"),
    ("clear", "Remove the ended downloads from the list"),
    ("stopall", "Stop all the downloads"),
    ("help", "How to use this bot"),
]

JPEG_SIGNATURE = b"\xff\xd8\xff"
UPLOAD_TIMEOUT = 60  # in seconds

logger = logging.getLogger("yubal-telegram-bot")


class SetupError(Exception):
    """A part of the setup cannot be done."""


async def set_up(bot: Bot, config: Config) -> bool:
    """Set up the bot, then return whether everything went well.

    A problem with a part of the setup does not prevent the other ones.
    """
    steps = {"group settings": _set_groups, "commands": _set_commands}
    if config.bot_name:
        steps["name"] = _set_name
    if config.bot_photo:
        steps["photo"] = _set_photo
    is_successful = True

    for what, step in steps.items():
        try:
            await step(bot, config)
        except (SetupError, TelegramError) as error:
            logger.error("The %s could not be updated: %s", what, error)
            is_successful = False
        else:
            logger.info("The %s: up to date.", what)

    return is_successful


async def _set_name(bot: Bot, config: Config) -> None:
    # Telegram only lets the name be changed a few times a day.
    if (await bot.get_my_name()).name != config.bot_name:
        await bot.set_my_name(config.bot_name)


async def _set_photo(bot: Bot, config: Config) -> None:
    try:
        photo = Path(config.bot_photo).read_bytes()
    except (OSError, ValueError) as error:
        reason = getattr(error, "strerror", None) or "its path is not valid"
        raise SetupError(f"the image cannot be read: {reason}") from None

    if not photo.startswith(JPEG_SIGNATURE):
        raise SetupError("the image is not a JPEG")

    await bot.set_my_profile_photo(
        InputProfilePhotoStatic(photo),
        read_timeout=UPLOAD_TIMEOUT,
        write_timeout=UPLOAD_TIMEOUT,
    )


async def _set_groups(bot: Bot, config: Config) -> None:
    # python-telegram-bot has no method for it yet.
    await bot.do_api_request(
        "setMySettings",
        api_kwargs={
            "can_join_groups": config.allow_groups,
            "can_read_all_group_messages": config.allow_groups
            and config.read_group_messages,
        },
    )


async def _set_commands(bot: Bot, config: Config) -> None:
    # Strangers would see the commands if they were not set for each chat.
    await bot.delete_my_commands()

    for id_ in config.allowed_users:
        if id_ < 0 and not config.allow_groups:
            continue
        try:
            await bot.set_my_commands(COMMANDS, scope=BotCommandScopeChat(id_))
        except (BadRequest, Forbidden):
            logger.warning(
                "The commands could not be updated for an allowed user or group: "
                "start the bot, or add it to the group, then try again."
            )
