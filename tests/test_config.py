"""Check how the settings are read."""

import httpx
import pytest

from yubal_telegram_bot.config import DEFAULT_YUBAL_URL, parse_config
from yubal_telegram_bot.yubal import Yubal

VARIABLES = {
    "BOT_TOKEN",
    "BOT_TOKEN_FILE",
    "ALLOWED_USERS",
    "ALLOWED_USERS_FILE",
    "ADMIN_USERS",
    "ADMIN_USERS_FILE",
    "SHOW_NAVIDROME_LINKS",
    "YUBAL_URL",
    "YUBAL_API_KEY",
    "YUBAL_API_KEY_FILE",
    "REPLY_TO_STRANGERS",
    "ALLOW_GROUPS",
    "READ_GROUP_MESSAGES",
    "BOT_NAME",
    "BOT_PHOTO",
}
ENV = {"BOT_TOKEN": "1:ENV", "ALLOWED_USERS": "7"}


@pytest.fixture
def load(monkeypatch, tmp_path):
    (tmp_path / "token").write_text("1:FILE\n")
    (tmp_path / "key").write_text("yubal_FILE\n")
    (tmp_path / "users").write_text("﻿# Us\n11 # me\n22,33\n", encoding="utf-8")
    (tmp_path / "empty").write_text("# 11\n")
    (tmp_path / "binary").write_bytes(b"\xff\xfe\x00")

    def load(argv=(), **env):
        for name in VARIABLES:
            monkeypatch.delenv(name, raising=False)
        for name, value in env.items():
            monkeypatch.setenv(name, value.format(dir=tmp_path))
        return parse_config([arg.format(dir=tmp_path) for arg in argv])

    return load


@pytest.mark.parametrize(
    ("argv", "env", "expected"),
    [
        (["-t", "1:CLI"], {"BOT_TOKEN": "1:ENV"}, "1:CLI"),
        (["-f", "{dir}/token"], {"BOT_TOKEN": "1:ENV"}, "1:FILE"),
        ([], {"BOT_TOKEN": "1:ENV", "BOT_TOKEN_FILE": "{dir}/token"}, "1:ENV"),
        ([], {"BOT_TOKEN": "", "BOT_TOKEN_FILE": "{dir}/token"}, "1:FILE"),
    ],
)
def test_token(load, argv, env, expected):
    assert load(argv, ALLOWED_USERS="7", **env).token == expected


@pytest.mark.parametrize(
    ("argv", "env", "expected"),
    [
        ([], {"ALLOWED_USERS": "7"}, {7}),
        ([], {"ALLOWED_USERS": " 7,8 ;9".replace(";", "\n")}, {7, 8, 9}),
        ([], {"ALLOWED_USERS": "7,\t8,,7,"}, {7, 8}),
        (["-u", "1"], {"ALLOWED_USERS": "7"}, {1}),
        (["-u", "1", "2,3"], {}, {1, 2, 3}),
        (["-u", "1", "-1007"], {}, {1, -1007}),
        ([], {"ALLOWED_USERS": "7,-1007"}, {7, -1007}),
        (["-U", "{dir}/users"], {"ALLOWED_USERS": "7"}, {11, 22, 33}),
        ([], {"ALLOWED_USERS_FILE": "{dir}/users"}, {11, 22, 33}),
    ],
)
def test_users(load, argv, env, expected):
    assert load(argv, BOT_TOKEN="1:ENV", **env).allowed_users == expected


@pytest.mark.parametrize(
    ("argv", "env", "url", "auth"),
    [
        ([], {}, DEFAULT_YUBAL_URL, None),
        ([], {"YUBAL_URL": ""}, DEFAULT_YUBAL_URL, None),
        ([], {"YUBAL_URL": "http://yubal:80/"}, "http://yubal:80", None),
        (["-y", "http://cli"], {"YUBAL_URL": "http://env"}, "http://cli", None),
        ([], {"YUBAL_URL": "https://x.example/y/"}, "https://x.example/y", None),
        ([], {"YUBAL_URL": "http://[::1]:8000"}, "http://[::1]:8000", None),
        (
            [],
            {"YUBAL_URL": "https://me:p%40ss:w@x.example/y"},
            "https://x.example/y",
            ("me", "p@ss:w"),
        ),
        ([], {"YUBAL_URL": "https://me@x.example"}, "https://x.example", ("me", "")),
    ],
)
def test_url(load, argv, env, url, auth):
    config = load(argv, **ENV, **env)
    assert config.yubal_url == url
    assert config.yubal_auth == auth


@pytest.mark.parametrize(
    ("argv", "env"),
    [
        ([], {}),
        ([], {"ALLOWED_USERS": "7"}),
        ([], {"BOT_TOKEN": "1:ENV"}),
        ([], {"BOT_TOKEN": "SECRET", "ALLOWED_USERS": "7"}),
        ([], {"BOT_TOKEN": "1:SECRET x", "ALLOWED_USERS": "7"}),
        (["-f", "{dir}/SECRET"], ENV),
        (["-f", "{dir}/binary"], ENV),
        (["-t", "1:SECRET", "-f", "{dir}/token"], ENV),
        ([], {"BOT_TOKEN": "1:ENV", "ALLOWED_USERS": " , "}),
        ([], {"BOT_TOKEN": "1:ENV", "ALLOWED_USERS_FILE": "{dir}/empty"}),
        ([], {"BOT_TOKEN": "1:ENV", "ALLOWED_USERS": "SECRET"}),
        ([], {"BOT_TOKEN": "1:ENV", "ALLOWED_USERS": "--7777"}),
        ([], {"BOT_TOKEN": "1:ENV", "ALLOWED_USERS": "0"}),
        ([], {"BOT_TOKEN": "1:ENV", "ALLOWED_USERS": "7777;8"}),
        ([], {"BOT_TOKEN": "1:ENV", "ALLOWED_USERS": "7_777"}),
        ([], {"BOT_TOKEN": "1:ENV", "ALLOWED_USERS": "+7777"}),
        ([], {"BOT_TOKEN": "1:ENV", "ALLOWED_USERS": "٧٧٧٧"}),
        ([], {"BOT_TOKEN": "1:ENV", "ALLOWED_USERS": "7" * 5000}),
        (["-u", "7777", "x"], ENV),
        ([], {**ENV, "YUBAL_URL": "SECRET"}),
        ([], {**ENV, "YUBAL_URL": "yubal:8000"}),
        ([], {**ENV, "YUBAL_URL": "ftp://me:SECRET@yubal"}),
        ([], {**ENV, "YUBAL_URL": "http://me:SECRET@"}),
        ([], {**ENV, "YUBAL_URL": "http://me:SECRET@yubal:port"}),
        ([], {**ENV, "YUBAL_URL": "http://me:SECRET@yubal:99999"}),
        ([], {**ENV, "YUBAL_URL": "http://me:SECRET@yu bal"}),
        ([], {**ENV, "YUBAL_URL": "http://me:SECRET@[yubal"}),
        ([], {**ENV, "YUBAL_URL": "http://me:SECRET@yubal/?x=y"}),
        ([], {**ENV, "YUBAL_URL": "http://me:SECRET@yubal/#x"}),
        (["-y", "http://me:SECRET@yubal:port"], ENV),
        ([], {**ENV, "REPLY_TO_STRANGERS": "SECRET"}),
        ([], {**ENV, "ALLOW_GROUPS": "SECRET"}),
        ([], {**ENV, "BOT_NAME": "x" * 65}),
    ],
)
def test_errors(load, argv, env, capsys):
    with pytest.raises(SystemExit) as error:
        load(argv, **env)

    assert error.value.code == 2
    output = capsys.readouterr().err
    assert "yubal-telegram-bot: error: " in output
    assert "SECRET" not in output
    assert "7777" not in output


@pytest.mark.parametrize(
    "flag", ["reply_to_strangers", "allow_groups", "read_group_messages"]
)
@pytest.mark.parametrize(
    ("option", "value", "expected"),
    [
        (None, None, False),
        (None, "", False),
        (None, "false", False),
        (None, "0", False),
        (None, "True", True),
        (None, "1", True),
        ("--", "false", True),
        ("--no-", "true", False),
    ],
)
def test_flags(load, flag, option, value, expected):
    argv = [option + flag.replace("_", "-")] if option else []
    env = {} if value is None else {flag.upper(): value}
    assert getattr(load(argv, **ENV, **env), flag) is expected


def test_private_admins_and_optional_links(load):
    config = load(**ENV)
    assert not config.admin_users and not config.show_navidrome_links
    config = load(**ENV, ADMIN_USERS="7", SHOW_NAVIDROME_LINKS="true")
    assert config.admin_users == {7} and config.show_navidrome_links
    config = load(
        ["--admin-users-file", "{dir}/users"],
        BOT_TOKEN="1:ENV",
        ALLOWED_USERS="11,22,33",
    )
    assert config.admin_users == {11, 22, 33}
    for admins in ("-10", "9", "0", "7,8"):
        with pytest.raises(SystemExit):
            load(BOT_TOKEN="1:ENV", ALLOWED_USERS="7,-10", ADMIN_USERS=admins)


def test_profile(load):
    for value in ("", " ", "false", "False"):
        config = load(**ENV, BOT_NAME=value, BOT_PHOTO=value)
        assert (config.bot_name, config.bot_photo) == (None, None)

    config = load(**ENV)
    assert (config.bot_name, config.bot_photo) == (None, None)
    assert not config.setup_bot

    config = load(["--setup-bot"], **ENV, BOT_NAME="Me", BOT_PHOTO="x.jpg")
    assert (config.bot_name, config.bot_photo) == ("Me", "x.jpg")
    assert config.setup_bot

    config = load(["--bot-name", "You", "--bot-photo", "y"], **ENV, BOT_NAME="Me")
    assert (config.bot_name, config.bot_photo) == ("You", "y")


@pytest.mark.parametrize(
    "value, expected",
    [
        ("default", "default"),
        (" Default ", "default"),
        ("yubal", "yubal"),
        ("YUBAL-SEC", "yubal-sec"),
        ("./yubal", "./yubal"),  # a file named so
        ("Logo.JPG", "Logo.JPG"),
    ],
)
def test_photo_keywords(load, value, expected):
    assert load(**ENV, BOT_PHOTO=value).bot_photo == expected


def test_secrets(load):
    config = load(**ENV, YUBAL_URL="https://me:PASSWORD@x.example")
    assert set(config.secrets) == {"1:ENV", "PASSWORD"}
    for secret in (*config.secrets, "7"):
        assert secret not in repr(config)


def test_url_is_used_properly(load):
    config = load(**ENV, YUBAL_URL="https://me:pass@x.example/y")
    yubal = Yubal(config.yubal_url, config.yubal_auth)
    request = yubal.client.build_request("GET", "/api/jobs")
    assert request.url == httpx.URL("https://x.example/y/api/jobs")


def test_api_key(load):
    assert load(**ENV).yubal_api_key is None
    assert load(**ENV, YUBAL_API_KEY=" ").yubal_api_key is None
    assert load(**ENV, YUBAL_API_KEY=" yubal_ENV\n").yubal_api_key == "yubal_ENV"
    assert load(**ENV, YUBAL_API_KEY_FILE="{dir}/key").yubal_api_key == "yubal_FILE"

    # Options come before the environment, and values before files.
    env = {**ENV, "YUBAL_API_KEY": "yubal_ENV", "YUBAL_API_KEY_FILE": "{dir}/key"}
    assert load(**env).yubal_api_key == "yubal_ENV"
    assert load(["-k", "yubal_OPTION"], **env).yubal_api_key == "yubal_OPTION"
    assert load(["-K", "{dir}/key"], **env).yubal_api_key == "yubal_FILE"
    assert load(["--yubal-api-key", "x"], **env).yubal_api_key == "x"


@pytest.mark.parametrize(
    "argv, env",
    [
        ((), {"YUBAL_API_KEY": "two words"}),
        ((), {"YUBAL_API_KEY": "chiave-è"}),
        ((), {"YUBAL_API_KEY_FILE": "{dir}/missing"}),
        ((), {"YUBAL_API_KEY_FILE": "{dir}/binary"}),
        (("-k", "x", "-K", "{dir}/key"), {}),
    ],
)
def test_wrong_api_key(load, capsys, argv, env):
    with pytest.raises(SystemExit):
        load(argv, **ENV, **env)

    assert "two words" not in capsys.readouterr().err


def test_api_key_is_a_secret(load):
    config = load(**ENV, YUBAL_API_KEY="yubal_SECRET")
    assert "yubal_SECRET" in config.secrets
    assert "yubal_SECRET" not in repr(config)


def test_api_key_is_sent(load):
    config = load(**ENV, YUBAL_API_KEY="yubal_KEY")
    yubal = Yubal(config.yubal_url, config.yubal_auth, api_key=config.yubal_api_key)
    request = yubal.client.build_request("GET", "/api/jobs")
    assert request.headers["Authorization"] == "Bearer yubal_KEY"
    assert "X-API-Key" not in request.headers

    # The password of a reverse proxy takes "Authorization" for itself.
    config = load(**ENV, YUBAL_API_KEY="yubal_KEY", YUBAL_URL="http://me:pass@x")
    yubal = Yubal(config.yubal_url, config.yubal_auth, api_key=config.yubal_api_key)
    assert yubal.client.headers["X-API-Key"] == "yubal_KEY"
    assert "Authorization" not in yubal.client.headers
    assert yubal.client.auth is not None

    # Yubal itself: nothing more than before is sent.
    config = load(**ENV)
    yubal = Yubal(config.yubal_url, config.yubal_auth, api_key=config.yubal_api_key)
    headers = yubal.client.build_request("GET", "/api/jobs").headers
    assert "Authorization" not in headers and "X-API-Key" not in headers
