# This file is a part of yubal-telegram-bot
#
# Copyright (c) 2026 Hearot
# SPDX-License-Identifier: MIT

"""Read the settings from the command line and the environment."""

import argparse
import os
import re
from collections.abc import Sequence
from dataclasses import dataclass, field
from pathlib import Path
from urllib.parse import unquote, urlsplit

import httpx

import yubal_telegram_bot

DEFAULT_YUBAL_URL = "http://127.0.0.1:8000"
MAX_BOT_NAME_LENGTH = 64

TOKEN = re.compile(r"[0-9]+:[A-Za-z0-9_-]+")
API_KEY = re.compile(r"[\x21-\x7e]+")  # what fits in an HTTP header
USER_ID = re.compile(r"-?[0-9]{1,16}")

TRUE_VALUES = {"1", "true", "yes", "on"}
FALSE_VALUES = {"", "0", "false", "no", "off"}

# The values of BOT_PHOTO that are not paths: the logo that suits the server,
# or the one of Yubal or of yubal-sec.
PHOTO_DEFAULT = "default"
PHOTO_YUBAL = "yubal"
PHOTO_YUBAL_SEC = "yubal-sec"
PHOTO_KEYWORDS = {PHOTO_DEFAULT, PHOTO_YUBAL, PHOTO_YUBAL_SEC}


@dataclass(frozen=True)
class Config:
    """The settings of the bot."""

    token: str = field(repr=False)
    allowed_users: frozenset[int] = field(repr=False)  # or groups, if negative
    yubal_url: str  # without the user name and the password
    yubal_auth: tuple[str, str] | None = field(default=None, repr=False)
    yubal_api_key: str | None = field(default=None, repr=False)  # for yubal-sec
    secrets: tuple[str, ...] = field(default=(), repr=False)  # to hide in the logs
    reply_to_strangers: bool = False
    allow_groups: bool = False
    read_group_messages: bool = False
    bot_name: str | None = None  # None means that it is left as it is.
    bot_photo: str | None = None  # The same. It is a path, or one of PHOTO_KEYWORDS.
    setup_bot: bool = False
    admin_users: frozenset[int] = field(default_factory=frozenset, repr=False)
    show_navidrome_links: bool = False


def parse_config(argv: Sequence[str] | None = None) -> Config:
    """Get the settings, or exit if they are missing or wrong.

    The errors never show the token and the IDs, since they end up in logs.
    """
    parser = argparse.ArgumentParser(
        prog="yubal-telegram-bot",
        description=yubal_telegram_bot.__doc__,
        epilog="The settings that are not given as options are taken from the "
        "environment variables (BOT_TOKEN, ALLOWED_USERS, YUBAL_URL, YUBAL_API_KEY, "
        "ADMIN_USERS, SHOW_NAVIDROME_LINKS and so on), or read from the files "
        "BOT_TOKEN_FILE, ADMIN_USERS_FILE, "
        "ALLOWED_USERS_FILE and YUBAL_API_KEY_FILE point to.",
    )
    group = parser.add_mutually_exclusive_group()
    group.add_argument("-t", "--token", help="the Telegram bot token")
    group.add_argument(
        "-f", "--token-file", help="a file containing the Telegram bot token"
    )
    group = parser.add_mutually_exclusive_group()
    group.add_argument(
        "-u",
        "--allowed-users",
        nargs="+",
        metavar="ID",
        help="the Telegram IDs of the users and groups that may use the bot",
    )
    group.add_argument(
        "-U", "--allowed-users-file", help="a file containing the IDs of the users"
    )
    group = parser.add_mutually_exclusive_group()
    group.add_argument(
        "--admin-users",
        nargs="+",
        metavar="ID",
        help="allow these users to manage subscriptions and the shared queue in private",
    )
    group.add_argument(
        "--admin-users-file", help="a file containing the IDs of administrators"
    )
    parser.add_argument(
        "--show-navidrome-links",
        action=argparse.BooleanOptionalAction,
        help="allow Yubal's Navidrome links on private download cards (default off)",
    )
    parser.add_argument(
        "-y", "--yubal-url", help=f"the URL of Yubal (default: {DEFAULT_YUBAL_URL})"
    )
    group = parser.add_mutually_exclusive_group()
    group.add_argument(
        "-k",
        "--yubal-api-key",
        metavar="KEY",
        help="the API key of yubal-sec, the fork of Yubal with a login "
        "(by default, none: Yubal itself has no keys)",
    )
    group.add_argument(
        "-K", "--yubal-api-key-file", help="a file containing the API key of yubal-sec"
    )
    parser.add_argument(
        "--reply-to-strangers",
        action=argparse.BooleanOptionalAction,
        help="tell the users that are not allowed their ID when they send /start "
        "(by default, they get no answer)",
    )
    parser.add_argument(
        "--allow-groups",
        action=argparse.BooleanOptionalAction,
        help="let the bot work in groups (by default, it does not)",
    )
    parser.add_argument(
        "--read-group-messages",
        action=argparse.BooleanOptionalAction,
        help="with --setup-bot, let the bot see all the messages in groups",
    )
    parser.add_argument(
        "--bot-name",
        help="with --setup-bot, the name of the bot (by default, it is not changed)",
    )
    parser.add_argument(
        "--bot-photo",
        metavar="PHOTO",
        help="with --setup-bot, a JPEG image for the bot, or the logo of 'yubal', "
        "of 'yubal-sec' or, with 'default', of the one at the URL of Yubal (by "
        "default, its photo is not changed)",
    )
    parser.add_argument(
        "--setup-bot",
        action="store_true",
        help="update the name, the photo, the group settings and the commands of the "
        "bot on Telegram, then exit",
    )
    args = parser.parse_args(argv)

    try:
        token = _parse_token(_get_setting("BOT_TOKEN", args.token, args.token_file))
        allowed_users = _parse_users(
            _get_setting(
                "ALLOWED_USERS",
                None if args.allowed_users is None else " ".join(args.allowed_users),
                args.allowed_users_file,
            )
        )
        admins = _get_setting(
            "ADMIN_USERS",
            None if args.admin_users is None else " ".join(args.admin_users),
            args.admin_users_file,
        )
        admin_users = _parse_users(admins) if admins else frozenset()
        if not admin_users <= allowed_users or any(id_ < 0 for id_ in admin_users):
            raise _ConfigError("ADMIN_USERS must contain only allowed user IDs")
        show_links = _get_flag("SHOW_NAVIDROME_LINKS", args.show_navidrome_links)
        yubal_url = args.yubal_url or os.environ.get("YUBAL_URL") or DEFAULT_YUBAL_URL
        yubal_url, yubal_auth = _parse_url(yubal_url.strip())
        yubal_api_key = _parse_api_key(
            _get_setting("YUBAL_API_KEY", args.yubal_api_key, args.yubal_api_key_file)
        )
        reply_to_strangers = _get_flag("REPLY_TO_STRANGERS", args.reply_to_strangers)
        allow_groups = _get_flag("ALLOW_GROUPS", args.allow_groups)
        read_group_messages = _get_flag("READ_GROUP_MESSAGES", args.read_group_messages)
        bot_name = _get_optional("BOT_NAME", args.bot_name)
        bot_photo = _get_optional("BOT_PHOTO", args.bot_photo)

        if bot_photo and bot_photo.lower() in PHOTO_KEYWORDS:
            bot_photo = bot_photo.lower()

        if bot_name and len(bot_name) > MAX_BOT_NAME_LENGTH:
            raise _ConfigError(
                f"the name of the bot is longer than {MAX_BOT_NAME_LENGTH} characters"
            )
    except _ConfigError as error:
        parser.error(str(error))

    secrets = [token]

    if yubal_auth and yubal_auth[1]:
        secrets.append(yubal_auth[1])
    if yubal_api_key:
        secrets.append(yubal_api_key)

    return Config(
        token,
        allowed_users,
        yubal_url,
        yubal_auth,
        yubal_api_key,
        tuple(secrets),
        reply_to_strangers,
        allow_groups,
        read_group_messages,
        bot_name,
        bot_photo,
        args.setup_bot,
        admin_users,
        show_links,
    )


class _ConfigError(Exception):
    """A setting is missing or wrong."""


def _get_setting(variable: str, value: str | None, file: str | None) -> str:
    """Get a setting from an option or from an environment variable, by priority."""
    if value is None and file is None:
        value = os.environ.get(variable) or None
        file = os.environ.get(f"{variable}_FILE") or None

    if value is None and file is not None:
        try:
            value = Path(file).read_text(encoding="utf-8-sig")
        except (OSError, ValueError) as error:  # or it is not a text file
            reason = getattr(error, "strerror", None) or "it is not valid"
            raise _ConfigError(f"cannot read {variable}_FILE: {reason}") from None

    return (value or "").strip()


def _parse_token(text: str) -> str:
    if not text:
        raise _ConfigError("no bot token given: use --token, --token-file or BOT_TOKEN")
    if not TOKEN.fullmatch(text):
        raise _ConfigError("the bot token is not valid: copy it from @BotFather")

    return text


def _parse_api_key(text: str) -> str | None:
    """Check the API key of yubal-sec, which Yubal does not need."""
    if not text:
        return None
    if not API_KEY.fullmatch(text):
        raise _ConfigError(
            "the API key of Yubal is not valid: it is a single word, as created "
            "by yubal-sec"
        )

    return text


def _parse_users(text: str) -> frozenset[int]:
    text = re.sub(r"#.*", "", text)  # Comments end with the line.
    ids = [id_ for id_ in re.split(r"[,\s]+", text) if id_]

    if not ids:
        raise _ConfigError(
            "no user is allowed: use --allowed-users, --allowed-users-file "
            "or ALLOWED_USERS"
        )
    if not all(USER_ID.fullmatch(id_) and int(id_) != 0 for id_ in ids):
        raise _ConfigError(
            "the allowed users are not valid: use their numeric IDs, or the ones of "
            "groups, which are negative, separated by commas or spaces"
        )

    return frozenset(map(int, ids))


def _get_optional(variable: str, option: str | None) -> str | None:
    """Get a setting that may be empty, or "false", so as not to be used."""
    value = os.environ.get(variable, "") if option is None else option
    value = value.strip()

    return None if value.lower() in ("", "false") else value


def _get_flag(variable: str, option: bool | None) -> bool:
    """Get a flag from an option or from an environment variable, by priority."""
    if option is not None:
        return option

    value = os.environ.get(variable, "").strip().lower()

    if value not in TRUE_VALUES | FALSE_VALUES:
        raise _ConfigError(f"{variable} is not valid: use true or false")

    return value in TRUE_VALUES


def _parse_url(url: str) -> tuple[str, tuple[str, str] | None]:
    """Split the URL of Yubal into the URL itself and the credentials in it."""
    error = _ConfigError(
        "the URL of Yubal is not valid: use something like http://192.0.2.1:8000"
    )

    try:
        parts = urlsplit(url)
        userinfo, _, host = parts.netloc.rpartition("@")
        clean_url = f"{parts.scheme}://{host}{parts.path.rstrip('/')}"
        _ = parts.port  # It raises an exception if it is not a number.
        httpx.URL(clean_url)
    except (ValueError, httpx.InvalidURL):
        raise error from None

    if (
        parts.scheme not in ("http", "https")
        or not parts.hostname
        or parts.query
        or parts.fragment
        or re.search(r"\s", url)
    ):
        raise error

    if not userinfo:
        return clean_url, None

    user, _, password = userinfo.partition(":")
    return clean_url, (unquote(user), unquote(password))
