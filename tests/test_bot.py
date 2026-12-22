"""Feed updates to the bot and check which requests it makes to Telegram and Yubal."""

import asyncio
import json
import logging
import re
from pathlib import Path
from types import SimpleNamespace
from xml.etree import ElementTree

import httpx
import pytest
import telegram
from telegram import Update
from telegram.error import InvalidToken
from telegram.ext import Application
from telegram.request import BaseRequest

from yubal_telegram_bot import bot as bot_module
from yubal_telegram_bot import cards, follower, links, yubal
from yubal_telegram_bot.bot import Bot, RedactingFormatter
from yubal_telegram_bot.config import Config
from yubal_telegram_bot.setup_bot import set_up
from yubal_telegram_bot.yubal import Yubal

VIDEO = "abcdEFGH-_0"
LIST = "PL0123456789abcdefghijABCDEFGHIJ-_"
TRACK_URL = f"https://music.youtube.com/watch?v={VIDEO}"
LIST_URL = f"https://music.youtube.com/playlist?list={LIST}"

JOB_ID = "0e264398-80c5-41b4-9684-174c4c5fc039"

USER = {"id": 1, "is_bot": False, "first_name": "User"}
GROUP_ID = -100123
STRANGER = {"id": 666, "is_bot": False, "first_name": "Stranger"}
BOT = {"id": 2, "is_bot": True, "first_name": "Bot", "username": "example_bot"}

TRACK = {"kind": "track", "title": "Song", "artist": "Band", "year": None}
ALBUM = {
    "kind": "album",
    "title": "LP",
    "artist": "Band",
    "year": 2025,
    "track_count": 13,
}
PLAYLIST = {"kind": "playlist", "title": "Mix", "artist": "Me", "track_count": 1}

# The card of a track, as Telegram gives it back when one of its buttons is tapped.
CARD = {
    "message_id": 5,
    "date": 1,
    "chat": {"id": 1, "type": "private"},
    "from": BOT,
    "text": "🎵 Track\nA <b> & C\nBand",
    "entities": [
        {"type": "bold", "offset": 9, "length": 9},
        {"type": "text_link", "offset": 9, "length": 9, "url": TRACK_URL},
    ],
    "link_preview_options": {"url": TRACK_URL, "prefer_small_media": True},
    "reply_markup": {
        "inline_keyboard": [[{"text": "Any", "callback_data": "any:thing"}]]
    },
}
HEADER = f'🎵 Track\n<b><a href="{TRACK_URL}">A &lt;b&gt; &amp; C</a></b>\nBand'

STOP_KEYBOARD = [[{"text": "⏹ Stop", "callback_data": f"stop:{JOB_ID}"}]]
CANCEL = [{"text": "✖️ Cancel", "callback_data": "cancel"}]


@pytest.fixture(autouse=True)
def intervals(monkeypatch):
    """Let the tests choose when messages are updated."""
    monkeypatch.setattr(follower, "POLL_INTERVAL", 60)
    monkeypatch.setattr(follower, "EDIT_INTERVAL", 0)


class FakeTelegram(BaseRequest):
    """Record the requests instead of sending them to Telegram."""

    read_timeout = 1

    def __init__(self):
        self.calls = []
        self.errors = {}  # the errors to give, by endpoint

    async def initialize(self):
        pass

    async def shutdown(self):
        pass

    async def do_request(self, url, method, request_data=None, *args, **kwargs):
        endpoint = url.rsplit("/", 1)[-1]

        if endpoint == "getMe":
            return 200, json.dumps({"ok": True, "result": BOT}).encode()

        parameters = request_data.parameters
        if request_data.multipart_data:
            # The files, such as a photo, are sent apart from the parameters.
            uploads = [file[1] for file in request_data.multipart_data.values()]
            parameters = {**parameters, "uploads": uploads}
        self.calls.append((endpoint, parameters))

        if self.errors.get(endpoint):
            error = self.errors[endpoint].pop(0)
            return error["error_code"], json.dumps({"ok": False, **error}).encode()

        result = {"name": "Old"} if endpoint == "getMyName" else True
        if endpoint == "sendMessage":
            chat_id = parameters["chat_id"]
            result = {
                "message_id": 5,
                "date": 1,
                "chat": {
                    "id": chat_id,
                    "type": "private" if chat_id > 0 else "supergroup",
                },
                "text": parameters["text"],
            }

        return 200, json.dumps({"ok": True, "result": result}).encode()


class FakeYubal:
    """Record the requests and give the answers that were set."""

    def __init__(self):
        self.calls = []
        self.answers = {
            "GET /api/health": (200, {"status": "healthy"}),
            "GET /api/info": (200, TRACK),
            "GET /api/jobs": (200, {"jobs": []}),
            "GET /api/jobs/sse": (404, {}),
            "POST /api/jobs": (201, {"id": JOB_ID}),
            "DELETE /api/jobs": (200, {"cleared": 2}),
            "POST /api/subscriptions": (201, {"id": "x"}),
            f"POST /api/jobs/{JOB_ID}/cancel": (200, {"message": "Job cancelled"}),
        }

    async def __call__(self, request):
        key = f"{request.method} {request.url.path}"
        url = request.url.params.get("url")
        if request.content:
            body = json.loads(request.content)
            url = body.get("url") if list(body) == ["url"] else body
        self.calls.append((key, url) if url else key)

        if key in ("GET /api/sec", "GET /api/auth/status"):
            # Yubal does not know them; yubal-sec does, if the test makes it one.
            answer = self.answers.get(key, (404, {"detail": "Not Found"}))
        else:
            answer = self.answers[key]
        await asyncio.sleep(0.01)  # as it would happen with the network
        if isinstance(answer, Exception):
            raise answer
        if isinstance(answer, httpx.Response):
            return answer
        return httpx.Response(answer[0], json=answer[1])

    def set_job(self, status, **kwargs):
        job = {"id": JOB_ID, "url": TRACK_URL, "status": status, **kwargs}
        self.answers["GET /api/jobs"] = (200, {"jobs": [job]})


class World:
    """The bot, Telegram, Yubal and what users do."""

    def __init__(
        self,
        reply_to_strangers=False,
        allow_groups=False,
        admin_users=frozenset({1}),
        show_links=False,
    ):
        self.telegram = FakeTelegram()
        self.yubal = FakeYubal()
        transport = httpx.MockTransport(self.yubal)
        self.bot = Bot(
            Yubal("http://yubal", transport=transport),
            frozenset({1, GROUP_ID}),
            reply_to_strangers,
            allow_groups,
            admin_users=admin_users,
            show_navidrome_links=show_links,
        )
        self.application = (
            Application.builder()
            .token("2:TOKEN")
            .request(self.telegram)
            .get_updates_request(FakeTelegram())
            .build()
        )
        self.bot.add_handlers(self.application)

    def pop(self):
        """Get the requests made to Telegram, apart from the least important ones."""
        calls = [call for call in self.telegram.calls if call[0] != "sendChatAction"]
        self.telegram.calls.clear()
        return calls

    async def update(self, **update):
        await self.application.process_update(
            Update.de_json({"update_id": 1, **update}, self.application.bot)
        )
        return self.pop()

    async def send(self, text, **kwargs):
        return await self.update(message=make_message(text, **kwargs))

    async def tap(self, data, message=CARD, user=USER):
        query = {"id": "1", "from": user, "chat_instance": "x", "data": data}
        if message:
            query["message"] = message
        return await self.update(callback_query=query)

    async def refresh(self):
        await self.bot.follower.refresh()
        return self.pop()


def make_message(text, chat_type="private", user=USER, **kwargs):
    entities = [
        {
            "type": "bot_command" if match[0].startswith("/") else "url",
            "offset": len(text[: match.start()].encode("utf-16-le")) // 2,
            "length": len(match[0]),
        }
        for match in re.finditer(r"^/\w+|\S+\.\S+/[^\s,]*", text)
    ]
    return {
        "message_id": 1,
        "date": 1,
        "chat": {"id": 1, "type": chat_type},
        "from": user,
        "text": text,
        "entities": entities,
        **kwargs,
    }


def run(scenario):
    async def start():
        world = World()
        async with world.application:
            return await scenario(world)

    return asyncio.run(start())


def get_texts(calls):
    return [parameters.get("text") for _, parameters in calls]


def get_keyboard(parameters):
    return parameters.get("reply_markup", {}).get("inline_keyboard")


def make_error(code, description, **parameters):
    return {"error_code": code, "description": description, "parameters": parameters}


# Cards


@pytest.mark.parametrize(
    ("url", "info", "text", "keyboard"),
    [
        (
            TRACK_URL,
            TRACK,
            f'🎵 Track\n<b><a href="{TRACK_URL}">Song</a></b>\nBand',
            [
                [{"text": "⬇️ Download", "callback_data": f"get:v:{VIDEO}"}],
                CANCEL,
            ],
        ),
        (
            LIST_URL,
            ALBUM,
            f'💿 Album\n<b><a href="{LIST_URL}">LP</a></b> (2025)\nBand · 13 tracks',
            [
                [{"text": "⬇️ Download", "callback_data": f"get:l:{LIST}"}],
                CANCEL,
            ],
        ),
        (
            LIST_URL,
            PLAYLIST,
            f'📃 Playlist\n<b><a href="{LIST_URL}">Mix</a></b>\nMe · 1 track',
            [
                [
                    {"text": "⬇️ Download", "callback_data": f"get:l:{LIST}"},
                    {"text": "🔔 Subscribe", "callback_data": f"sub:{LIST}"},
                ],
                [{"text": "🔔 Subscribe + download", "callback_data": f"both:{LIST}"}],
                CANCEL,
            ],
        ),
        (
            f"{TRACK_URL}&list={LIST}",
            TRACK,
            f'🎵 Track\n<b><a href="{TRACK_URL}">Song</a></b>\nBand',
            [
                [
                    {"text": "⬇️ Track", "callback_data": f"get:v:{VIDEO}"},
                    {"text": "📃 Whole playlist", "callback_data": f"show:{LIST}"},
                ],
                CANCEL,
            ],
        ),
    ],
)
def test_card(url, info, text, keyboard):
    async def scenario(world):
        world.yubal.answers["GET /api/info"] = (200, info)
        ((endpoint, parameters),) = await world.send(url)
        assert endpoint == "sendMessage"
        assert parameters["text"] == text
        assert parameters["parse_mode"] == "HTML"
        assert get_keyboard(parameters) == keyboard
        canonical_url = url.split("&")[0]
        assert parameters["link_preview_options"] == {
            "url": canonical_url,
            "prefer_small_media": True,
        }
        assert world.yubal.calls == [("GET /api/info", canonical_url)]

    run(scenario)


def test_card_is_escaped():
    async def scenario(world):
        info = {
            "kind": "<i>",
            "title": "<b>x</b>\n\n&amp; " + "y" * 999,
            "artist": '<a href="evil">  z',
            "year": "<u>",
            "track_count": "<s>",
        }
        world.yubal.answers["GET /api/info"] = (200, info)
        ((_, parameters),) = await world.send(TRACK_URL)
        text = parameters["text"]
        assert "&lt;b&gt;x&lt;/b&gt; &amp;amp; yyy" in text
        assert set(re.findall("<[^>]+>", text)) == {
            "<b>",
            "</b>",
            f'<a href="{TRACK_URL}">',
            "</a>",
        }
        assert len(text) < 500
        assert "\n\n" not in text

    run(scenario)


@pytest.mark.parametrize(
    ("answer", "text"),
    [
        (
            (404, {"error": "track_not_found", "message": "No <b>\n& track"}),
            "⚠️ No &lt;b&gt; &amp; track",
        ),
        ((422, {"detail": [{"msg": "Bad URL"}]}), "⚠️ Bad URL"),
        ((502, {"error": "upstream_api_error", "message": "Oops"}), "⚠️ Oops"),
        ((500, "x"), "⚠️ Yubal answered with the HTTP error 500."),
        (httpx.ConnectError("http://me:pass@x"), f"⚠️ {yubal.UNREACHABLE_TEXT}"),
        (httpx.ReadTimeout("http://me:pass@x"), f"⚠️ {yubal.UNREACHABLE_TEXT}"),
        ((200, {}), f"⚠️ {yubal.UNEXPECTED_TEXT}"),
    ],
)
def test_card_error(answer, text):
    async def scenario(world):
        world.yubal.answers["GET /api/info"] = answer
        ((_, parameters),) = await world.send(TRACK_URL)
        assert parameters["text"] == f"{text}\n{TRACK_URL}"
        assert get_keyboard(parameters) is None

        # The playlist might work.
        ((_, parameters),) = await world.send(f"{TRACK_URL}&list={LIST}")
        assert get_keyboard(parameters) == [
            [{"text": "📃 Whole playlist", "callback_data": f"show:{LIST}"}],
            CANCEL,
        ]

    run(scenario)


def test_several_links():
    async def scenario(world):
        calls = await world.send(
            f"😀 youtu.be/{VIDEO}, and {TRACK_URL}&si=x again, "
            f"{LIST_URL} https://example.com/x https://youtube.com/@x "
            "https://music.youtube.com/browse/MPREb_x https://youtube.com/@y"
        )
        assert [url for _, url in world.yubal.calls] == [TRACK_URL, LIST_URL]
        assert get_texts(calls)[2:] == [
            f"⚠️ {links.UNSUPPORTED_TEXT}\n⚠️ {links.ALBUM_PAGE_TEXT}"
        ]

    run(scenario)


def test_too_many_links():
    async def scenario(world):
        calls = await world.send(
            " ".join(f"https://youtu.be/{VIDEO[:-1]}{i:x}" for i in range(11))
        )
        assert len(calls) == 11
        assert calls[-1][1]["text"] == "⚠️ Too many links: only the first 10 were taken."
        assert len(world.yubal.calls) == 10

    run(scenario)


def test_caption_and_text_link():
    async def scenario(world):
        entity = {"type": "text_link", "offset": 0, "length": 2, "url": TRACK_URL}
        photo = [{"file_id": "x", "file_unique_id": "x", "width": 1, "height": 1}]
        message = make_message("", caption="Hi", caption_entities=[entity], photo=photo)
        del message["text"]
        ((_, parameters),) = await world.update(message=message)
        assert "Song" in parameters["text"]

    run(scenario)


@pytest.mark.parametrize("text", ["Hi", "Hi https://example.com/x"])
def test_no_link(text):
    async def scenario(world):
        assert get_texts(await world.send(text)) == [cards.HINT_TEXT]
        assert world.yubal.calls == []

    run(scenario)


# Groups


def make_group_message(text, chat_id, user, **kwargs):
    chat = {"id": chat_id, "type": "supergroup", "title": "Group"}
    return {**make_message(text, user=user, **kwargs), "chat": chat}


@pytest.mark.parametrize(
    ("allow_groups", "chat_id", "user", "is_served"),
    [
        (True, GROUP_ID, STRANGER, True),
        (True, GROUP_ID, USER, True),
        (True, -100999, USER, True),
        (True, -100999, STRANGER, False),
        (False, GROUP_ID, STRANGER, False),
        (False, GROUP_ID, USER, False),
        (False, -100999, USER, False),
    ],
)
def test_groups(allow_groups, chat_id, user, is_served):
    async def scenario(_):
        world = World(allow_groups=allow_groups)
        async with world.application:
            for text in (TRACK_URL, "/queue", "/help"):
                message = make_group_message(text, chat_id, user)
                calls = await world.update(message=message)
                assert [c for c, _ in calls] == ["sendMessage"] * is_served

            # It is a chat between people: no hints.
            message = make_group_message("Hi", chat_id, user)
            assert await world.update(message=message) == []

            chat = {"id": chat_id, "type": "supergroup", "title": "Group"}
            calls = await world.tap(f"get:v:{VIDEO}", {**CARD, "chat": chat}, user)
            assert bool(calls) == is_served
            assert (("POST /api/jobs", TRACK_URL) in world.yubal.calls) == is_served

    run(scenario)


def test_allowed_group_does_not_allow_private_chats():
    async def scenario(_):
        world = World(reply_to_strangers=True, allow_groups=True)
        async with world.application:
            assert await world.send(TRACK_URL, user=STRANGER) == []
            assert await world.tap("cancel", user=STRANGER) == []
            message = make_group_message("/start", -100999, STRANGER)
            assert await world.update(message=message) == []

    run(scenario)


# Who may use the bot


@pytest.mark.parametrize(
    "update",
    [
        {"message": make_message(TRACK_URL, user=STRANGER)},
        {"message": make_message("Hi", user=STRANGER)},
        {"message": make_message("/queue", user=STRANGER)},
        {"message": make_message("/help", user=STRANGER)},
        {"message": make_message("/start", user=STRANGER)},
        {"message": make_message("/start x", user=STRANGER)},
        {"message": make_message("/start", user=STRANGER, chat_type="group")},
        {"edited_message": make_message("/start", user=STRANGER)},
        {"message": make_message(TRACK_URL, chat_type="group")},
        {"message": make_message("/start", chat_type="supergroup")},
        {"message": make_message("/queue", chat_type="group")},
        {"edited_message": make_message(TRACK_URL)},
        {"channel_post": make_message(TRACK_URL, chat_type="channel")},
        {"message": make_message("/unknown")},
    ],
)
def test_ignored(update):
    async def scenario(world):
        assert await world.update(**update) == []
        assert world.yubal.calls == []

    run(scenario)


def test_stranger_is_told_the_id_if_enabled():
    async def scenario(_):
        world = World(reply_to_strangers=True)
        async with world.application:
            ((endpoint, parameters),) = await world.send("/start", user=STRANGER)
            assert endpoint == "sendMessage"
            assert "<code>666</code>" in parameters["text"]

            for text in ("Hi", TRACK_URL, "/help", "/queue"):
                assert await world.send(text, user=STRANGER) == []

            ((_, parameters),) = await world.send("/start")
            assert parameters["text"] == cards.HELP_TEXT + cards.ADMIN_HELP

    run(scenario)


@pytest.mark.parametrize(
    "data",
    [
        f"get:v:{VIDEO}",
        f"sub:{LIST}",
        f"show:{LIST}",
        f"stop:{JOB_ID}",
        "cancel",
        "stopall",
    ],
)
def test_forged_taps(data):
    async def scenario(world):
        for message in (CARD, None):
            assert await world.tap(data, message, user=STRANGER) == []

        group = {**CARD, "chat": {"id": -1, "type": "group"}}
        assert await world.tap(data, group) == []

        assert world.yubal.calls == []

    run(scenario)


@pytest.mark.parametrize(
    "data",
    [
        "",
        "x",
        "get",
        f"get:{VIDEO}",
        f"get:x:{VIDEO}",
        f"get:v:{VIDEO}x",
        f"get:v:{VIDEO}\n",
        f"get:v:{VIDEO}:x",
        f"get:v:{VIDEO[:-1]}&",
        f"get:l:RD{VIDEO}",
        "get:l:LM",
        "get:l:../../x",
        f"sub:v:{VIDEO}",
        f"sub:l:{LIST}",
        "sub:WL",
        f"show:v:{VIDEO}",
        "stop:",
        "stop:../subscriptions",
        "stop:x:y",
        f"stop:{JOB_ID}\n",
        "cancel:x",
    ],
)
def test_wrong_data(data):
    async def scenario(world):
        calls = await world.tap(data)
        assert [endpoint for endpoint, _ in calls] in ([], ["answerCallbackQuery"])
        assert world.yubal.calls == []

    run(scenario)


@pytest.mark.parametrize(
    "message", [None, {"message_id": 5, "date": 0, "chat": CARD["chat"]}]
)
def test_tap_on_inaccessible_message(message):
    async def scenario(world):
        ((endpoint, parameters),) = await world.tap(f"get:v:{VIDEO}", message)
        assert endpoint == "answerCallbackQuery"
        assert parameters["text"] == cards.EXPIRED_TEXT
        assert world.yubal.calls == []

    run(scenario)


# Commands


@pytest.mark.parametrize("command", ["/start", "/start x", "/help"])
def test_help(command):
    async def scenario(world):
        ((endpoint, parameters),) = await world.send(command)
        assert endpoint == "sendMessage"
        assert parameters["text"] == cards.HELP_TEXT + cards.ADMIN_HELP
        assert parameters["link_preview_options"] == {"is_disabled": True}

    run(scenario)


def test_queue():
    async def scenario(world):
        assert get_texts(await world.send("/queue")) == [cards.EMPTY_QUEUE_TEXT]

        job = {"id": "x", "url": "http://x/<b>", "progress": 41.7}
        jobs = [
            {**job, "status": "completed", "content_info": {**TRACK, "title": "1<"}},
            {**job, "status": "failed", "content_info": {**TRACK, "title": "2"}},
            {**job, "status": "downloading", "content_info": {**TRACK, "title": "3"}},
            {**job, "status": "pending"},
        ]
        world.yubal.answers["GET /api/jobs"] = (200, {"jobs": jobs})
        ((_, parameters),) = await world.send("/queue")
        assert parameters["link_preview_options"] == {"is_disabled": True}
        assert parameters["text"].split("\n\n") == [
            "<b>3</b> · Band\n⬇️ Downloading… 42%",
            "<b>Download</b>\n⏳ Queued…",
            f"<b>2</b> · Band\n{cards.FAILED_TEXT}",
            "<b>1&lt;</b> · Band\n✅ Done.",
        ]

        info = {**TRACK, "title": "&" * 999, "artist": "&" * 999}
        jobs = [{**job, "status": "failed", "content_info": info}] * 200
        world.yubal.answers["GET /api/jobs"] = (200, {"jobs": jobs})
        ((_, parameters),) = await world.send("/queue")
        assert parameters["text"].endswith("…and 190 more.")
        visible_text = parameters["text"].replace("&amp;", "&")
        assert len(visible_text) < 4096

        world.yubal.answers["GET /api/jobs"] = httpx.ConnectError("x")
        assert get_texts(await world.send("/queue")) == [f"⚠️ {yubal.UNREACHABLE_TEXT}"]

    run(scenario)


def test_global_operations_require_a_private_admin():
    async def scenario(_):
        for admins, group in [(frozenset(), False), (frozenset({1}), True)]:
            world = World(allow_groups=True, admin_users=admins)
            async with world.application:
                chat = {"id": GROUP_ID, "type": "supergroup"} if group else CARD["chat"]
                for cmd in (
                    "/clear",
                    "/stopall",
                    "/rescan",
                    "/sync",
                    "/subscriptions",
                    f"/subscribe {LIST_URL} favorites",
                ):
                    await world.send(cmd, chat=chat)
                for data in (
                    "stopall",
                    "pause:x",
                    "resume:x",
                    "sync:x",
                    "remove:x",
                    "manage:x",
                    "delete:x",
                    "subs:0",
                    "add:x:favorites",
                    "drop:x:never_played",
                ):
                    await world.tap(data, {**CARD, "chat": chat})
                assert world.yubal.calls == []

    run(scenario)


def test_clear():
    async def scenario(world):
        (text,) = get_texts(await world.send("/clear"))
        assert "Removed 2 downloads" in text
        assert world.yubal.calls == ["DELETE /api/jobs"]

        world.yubal.answers["DELETE /api/jobs"] = (200, {"cleared": 0})
        assert get_texts(await world.send("/clear")) == [cards.NOTHING_TO_CLEAR_TEXT]

        world.yubal.answers["DELETE /api/jobs"] = httpx.ConnectError("x")
        assert get_texts(await world.send("/clear")) == [f"⚠️ {yubal.UNREACHABLE_TEXT}"]

    run(scenario)


def test_clear_updates_the_cards_first():
    async def scenario(world):
        await world.tap(f"get:v:{VIDEO}")
        world.yubal.set_job("completed")
        calls = await world.send("/clear")
        assert "✅ Done." in calls[0][1]["text"]
        assert "Removed 2 downloads" in calls[1][1]["text"]

    run(scenario)


QUESTION = {**CARD, "text": "⏹ Stop 2 downloads?", "entities": []}


def test_stop_all():
    async def scenario(world):
        assert get_texts(await world.send("/stopall")) == [cards.NOTHING_TO_STOP_TEXT]

        jobs = [
            {"id": id_, "url": TRACK_URL, "status": status}
            for id_, status in [
                ("a", "completed"),
                ("b", "downloading"),
                ("c", "pending"),
                ("d", "pending"),
            ]
        ]
        world.yubal.answers["GET /api/jobs"] = (200, {"jobs": jobs})
        ((_, parameters),) = await world.send("/stopall")
        assert parameters["text"] == "⏹ Stop 3 downloads?"
        assert [
            [button["callback_data"] for button in row]
            for row in parameters["reply_markup"]["inline_keyboard"]
        ] == [["stopall"], ["cancel"]]

        for id_ in "bd":
            world.yubal.answers[f"POST /api/jobs/{id_}/cancel"] = (200, {})
        conflict = {"error": "job_conflict", "message": "Job already finished"}
        world.yubal.answers["POST /api/jobs/c/cancel"] = (409, conflict)
        world.yubal.calls.clear()

        (_, (endpoint, parameters)) = await world.tap("stopall", QUESTION)
        assert endpoint == "editMessageText"
        assert parameters["text"].endswith("\n\n⏹ Stopped 2 downloads.")
        assert world.yubal.calls == [
            "GET /api/jobs",
            *(f"POST /api/jobs/{id_}/cancel" for id_ in "dcb"),
        ]

        world.yubal.answers["POST /api/jobs/d/cancel"] = httpx.ConnectError("x")
        (_, (_, parameters)) = await world.tap("stopall", QUESTION)
        assert parameters["text"].endswith(yubal.UNREACHABLE_TEXT)
        assert "reply_markup" in parameters

    run(scenario)


# Downloads


def test_download():
    async def scenario(world):
        (_, (endpoint, parameters)) = await world.tap(f"get:v:{VIDEO}")
        assert world.yubal.calls == [("POST /api/jobs", TRACK_URL)]
        assert endpoint == "editMessageText"
        assert parameters["message_id"] == 5
        assert parameters["text"] == f"{HEADER}\n\n⏳ Queued…"
        assert parameters["parse_mode"] == "HTML"
        assert parameters["link_preview_options"] == CARD["link_preview_options"]
        assert get_keyboard(parameters) == STOP_KEYBOARD

        world.yubal.set_job("pending")
        assert await world.refresh() == []

        for status, progress, text in [
            ("fetching_info", 1, "🔎 Fetching info…"),
            ("downloading", 33.4, "⬇️ Downloading… 33%"),
            ("downloading", 80, "⬇️ Downloading… 80%"),
            ("importing", 90, "📥 Importing…"),
            ("from_the_<future>", 0, "⏳ from_the_&lt;future&gt;"),
        ]:
            world.yubal.set_job(status, progress=progress)
            ((endpoint, parameters),) = await world.refresh()
            assert endpoint == "editMessageText"
            assert parameters["text"] == f"{HEADER}\n\n{text}"
            assert get_keyboard(parameters) == STOP_KEYBOARD
            assert await world.refresh() == []

    run(scenario)


@pytest.mark.parametrize(
    ("job", "text"),
    [
        ({"status": "completed"}, "✅ Done."),
        (
            {"status": "completed", "download_stats": {"success": 12, "failed": 0}},
            "✅ Done: 12 downloaded.",
        ),
        (
            {
                "status": "completed",
                "download_stats": {
                    "success": 1,
                    "failed": 2,
                    "skipped_by_reason": {"file_exists": 3, "ugc": 4, "new": 5},
                },
            },
            "⚠️ Done: 1 downloaded, 3 already there, 9 skipped, 2 failed.",
        ),
        (
            {"status": "completed", "download_stats": {"success": 0, "failed": 0}},
            "✅ Done: nothing to download.",
        ),
        ({"status": "failed"}, cards.FAILED_TEXT),
        ({"status": "cancelled"}, "⏹ Stopped."),
        (None, cards.LOST_TEXT),
    ],
)
def test_end_of_download(job, text):
    async def scenario(world):
        await world.tap(f"get:v:{VIDEO}")
        if job:
            world.yubal.set_job(**job)
        ((endpoint, parameters),) = await world.refresh()
        assert endpoint == "editMessageText"
        assert parameters["text"] == f"{HEADER}\n\n{text}"
        assert get_keyboard(parameters) is None

        # It is not followed anymore.
        world.yubal.calls.clear()
        assert await world.refresh() == []
        assert world.yubal.calls == []

    run(scenario)


def test_double_tap():
    async def scenario(world):
        await asyncio.gather(*(world.tap(f"get:v:{VIDEO}") for _ in range(3)))
        world.yubal.set_job("completed")
        await world.refresh()
        await world.tap(f"get:v:{VIDEO}")
        assert world.yubal.calls.count(("POST /api/jobs", TRACK_URL)) == 1

        # The same link may be downloaded again from another card.
        await world.tap(f"get:v:{VIDEO}", {**CARD, "message_id": 6})
        assert world.yubal.calls.count(("POST /api/jobs", TRACK_URL)) == 2

    run(scenario)


@pytest.mark.parametrize(
    ("answer", "text"),
    [
        ((409, {"error": "queue_full", "message": "Queue is full."}), "Queue is full."),
        (httpx.ConnectError("x"), yubal.UNREACHABLE_TEXT),
    ],
)
def test_download_error(answer, text):
    async def scenario(world):
        world.yubal.answers["POST /api/jobs"] = answer
        (_, (endpoint, parameters)) = await world.tap(f"get:v:{VIDEO}")
        assert endpoint == "editMessageText"
        assert parameters["text"] == f"{HEADER}\n\n⚠️ {text}"
        keyboard = CARD["reply_markup"]["inline_keyboard"]
        assert get_keyboard(parameters) == keyboard

        # It may be tried again. The header stays the same.
        world.yubal.answers["POST /api/jobs"] = (201, {"id": JOB_ID})
        card = {**CARD, "text": f"{CARD['text']}\n\n⚠️ {text}"}
        (_, (_, parameters)) = await world.tap(f"get:v:{VIDEO}", card)
        assert parameters["text"] == f"{HEADER}\n\n⏳ Queued…"

    run(scenario)


def test_late_tap():
    async def scenario(world):
        description = "Bad Request: query is too old and response timeout expired"
        world.telegram.errors["answerCallbackQuery"] = [make_error(400, description)]
        calls = await world.tap(f"get:v:{VIDEO}")
        assert calls[-1][0] == "editMessageText"

    run(scenario)


def test_stop():
    async def scenario(world):
        await world.tap(f"get:v:{VIDEO}")
        world.yubal.calls.clear()
        ((endpoint, parameters),) = await world.tap(f"stop:{JOB_ID}")
        assert endpoint == "answerCallbackQuery"
        assert "text" not in parameters
        assert world.yubal.calls == [f"POST /api/jobs/{JOB_ID}/cancel"]

        world.yubal.set_job("cancelled")
        ((_, parameters),) = await world.refresh()
        assert parameters["text"] == f"{HEADER}\n\n⏹ Stopped."

    run(scenario)


@pytest.mark.parametrize(
    ("answer", "job", "text"),
    [
        ((200, {}), "cancelled", "⏹ Stopped."),
        ((409, {"error": "job_conflict"}), "completed", "✅ Done."),
        ((404, {"error": "job_not_found"}), None, cards.LOST_TEXT),
    ],
)
def test_stop_after_restart(answer, job, text):
    async def scenario(world):
        world.yubal.answers[f"POST /api/jobs/{JOB_ID}/cancel"] = answer
        card = {**CARD, "text": f"{CARD['text']}\n\n⬇️ Downloading… 12%"}
        (_, (_, parameters)) = await world.tap(f"stop:{JOB_ID}", card)
        assert parameters["text"] == f"{HEADER}\n\n⏹ Stopping…"

        if job:
            world.yubal.set_job(job)
        ((_, parameters),) = await world.refresh()
        assert parameters["text"] == f"{HEADER}\n\n{text}"
        assert get_keyboard(parameters) is None

    run(scenario)


def test_stop_error():
    async def scenario(world):
        world.yubal.answers[f"POST /api/jobs/{JOB_ID}/cancel"] = httpx.ConnectError("x")
        ((endpoint, parameters),) = await world.tap(f"stop:{JOB_ID}")
        assert endpoint == "answerCallbackQuery"
        assert parameters["text"] == f"⚠️ {yubal.UNREACHABLE_TEXT}"

    run(scenario)


# The other buttons


@pytest.mark.parametrize(
    ("answer", "text"),
    [
        ((201, {"id": "x"}), cards.SUBSCRIBED_TEXT),
        (
            (409, {"error": "subscription_conflict", "message": "x"}),
            cards.ALREADY_SUBSCRIBED_TEXT,
        ),
    ],
)
def test_subscribe(answer, text):
    async def scenario(world):
        world.yubal.answers["POST /api/subscriptions"] = answer
        (_, (_, parameters)) = await world.tap(f"sub:{LIST}")
        assert world.yubal.calls == [("POST /api/subscriptions", LIST_URL)]
        assert parameters["text"] == f"{HEADER}\n\n{text}"
        assert get_keyboard(parameters) == [
            [{"text": "⬇️ Download", "callback_data": f"get:l:{LIST}"}]
        ]

    run(scenario)


def test_subscribe_and_download_handles_a_preexisting_subscription():
    async def scenario(world):
        world.yubal.answers["POST /api/subscriptions"] = (
            409,
            {"error": "subscription_conflict"},
        )
        await asyncio.gather(world.tap(f"both:{LIST}"), world.tap(f"both:{LIST}"))
        assert world.yubal.calls == [
            ("POST /api/subscriptions", LIST_URL),
            ("POST /api/jobs", LIST_URL),
        ]
        world.yubal.set_job("completed")
        (text,) = get_texts(await world.refresh())
        assert "Already subscribed" in text and "Done" in text

    run(scenario)


SUB = {"id": JOB_ID, "url": LIST_URL, "name": "Mix <a>", "enabled": True}
SUB_PATH = f"/api/subscriptions/{JOB_ID}"


def actions(result):
    return [b["callback_data"] for row in get_keyboard(result) for b in row]


def test_manage_subscriptions_in_private():
    async def scenario(world):
        world.yubal.answers.update(
            {
                "GET /api/subscriptions": (200, {"items": [SUB]}),
                f"PATCH {SUB_PATH}": (200, {**SUB, "enabled": False}),
                f"DELETE {SUB_PATH}": (204, None),
                f"POST {SUB_PATH}/sync": (200, {"job_ids": ["new"]}),
                "POST /api/subscriptions/sync": (200, {"job_ids": ["x", "y"]}),
            }
        )
        ((_, result),) = await world.send("/subscriptions")
        assert "Mix" in str(get_keyboard(result))
        _, (_, result) = await world.tap(actions(result)[0])
        assert "Mix &lt;a&gt;" in result["text"]
        assert f"pause:{JOB_ID}" in actions(result)
        _, (_, result) = await world.tap(f"pause:{JOB_ID}")
        assert (f"PATCH {SUB_PATH}", {"enabled": False}) in world.yubal.calls
        assert f"resume:{JOB_ID}" in actions(result)
        world.yubal.answers[f"PATCH {SUB_PATH}"] = (200, SUB)
        await world.tap(f"resume:{JOB_ID}")
        assert (f"PATCH {SUB_PATH}", {"enabled": True}) in world.yubal.calls
        await world.tap(f"sync:{JOB_ID}")
        assert f"POST {SUB_PATH}/sync" in world.yubal.calls
        assert "2 downloads" in get_texts(await world.send("/sync"))[0]

        _, (_, result) = await world.tap(f"remove:{JOB_ID}")
        assert f"DELETE {SUB_PATH}" not in world.yubal.calls
        assert "Unsubscribe" in result["text"]
        await world.tap(actions(result)[0])
        assert f"DELETE {SUB_PATH}" in world.yubal.calls

    run(scenario)


def test_subscribe_error():
    async def scenario(world):
        answer = (404, {"error": "playlist_not_found", "message": "Not <found>"})
        world.yubal.answers["POST /api/subscriptions"] = answer
        (_, (_, parameters)) = await world.tap(f"sub:{LIST}")
        assert parameters["text"] == f"{HEADER}\n\n⚠️ Not &lt;found&gt;"
        assert get_keyboard(parameters) == CARD["reply_markup"]["inline_keyboard"]

    run(scenario)


@pytest.mark.parametrize("data", [f"sub:{LIST}", f"show:{LIST}", "cancel"])
def test_progress_is_not_hidden(data):
    async def scenario(world):
        await world.tap(f"get:v:{VIDEO}")
        assert [endpoint for endpoint, _ in await world.tap(data)] == [
            "answerCallbackQuery"
        ]

    run(scenario)


def test_show_playlist():
    async def scenario(world):
        world.yubal.answers["GET /api/info"] = (200, PLAYLIST)
        (_, (_, parameters)) = await world.tap(f"show:{LIST}")
        assert world.yubal.calls == [("GET /api/info", LIST_URL)]
        assert parameters["text"].startswith("📃 Playlist\n")
        assert parameters["link_preview_options"]["url"] == LIST_URL
        assert get_keyboard(parameters)[0] == [
            {"text": "⬇️ Download", "callback_data": f"get:l:{LIST}"},
            {"text": "🔔 Subscribe", "callback_data": f"sub:{LIST}"},
        ]

        world.yubal.answers["GET /api/info"] = httpx.ConnectError("x")
        (_, (_, parameters)) = await world.tap(f"show:{LIST}")
        assert parameters["text"] == f"{HEADER}\n\n⚠️ {yubal.UNREACHABLE_TEXT}"
        assert get_keyboard(parameters) == CARD["reply_markup"]["inline_keyboard"]

    run(scenario)


def test_cancel():
    async def scenario(world):
        (_, (_, parameters)) = await world.tap("cancel")
        assert parameters["text"] == f"{HEADER}\n\n✖️ Cancelled."
        assert get_keyboard(parameters) is None
        assert world.yubal.calls == []

    run(scenario)


# Following downloads


def test_messages_are_not_edited_too_often(monkeypatch):
    async def scenario(world):
        monkeypatch.setattr(follower, "EDIT_INTERVAL", 0.2)
        await world.tap(f"get:v:{VIDEO}")
        world.yubal.set_job("completed")
        assert await world.refresh() == []

        # The end of the download is not missed, even if Yubal forgets about it.
        world.yubal.answers["GET /api/jobs"] = (200, {"jobs": []})
        await asyncio.sleep(0.2)
        assert get_texts(await world.refresh()) == [f"{HEADER}\n\n✅ Done."]

    run(scenario)


def test_flood_control():
    async def scenario(world):
        description = "Too Many Requests: retry after 1"
        too_many = make_error(429, description, retry_after=1)
        world.telegram.errors["editMessageText"] = [too_many]
        await world.tap(f"get:v:{VIDEO}")
        world.yubal.set_job("completed")
        assert await world.refresh() == []
        assert world.bot.follower.followed
        await asyncio.sleep(1)
        assert get_texts(await world.refresh()) == [f"{HEADER}\n\n✅ Done."]

    run(scenario)


@pytest.mark.parametrize(
    ("problem", "is_followed"),
    [
        (make_error(400, "Bad Request: message is not modified: x"), True),
        (make_error(502, "Bad Gateway"), True),
        (make_error(400, "Bad Request: message to edit not found"), False),
        (make_error(403, "Forbidden: bot was blocked by the user"), False),
    ],
)
def test_edit_errors(problem, is_followed):
    async def scenario(world):
        world.telegram.errors["editMessageText"] = [problem]
        await world.tap(f"get:v:{VIDEO}")
        assert bool(world.bot.follower.followed) == is_followed
        world.yubal.set_job("completed")
        expected = [f"{HEADER}\n\n✅ Done."] if is_followed else []
        assert get_texts(await world.refresh()) == expected

    run(scenario)


def test_outage(caplog):
    async def scenario(world):
        await world.tap(f"get:v:{VIDEO}")
        for answer in (httpx.ConnectError("x"), (502, "x"), httpx.ReadTimeout("x")):
            world.yubal.answers["GET /api/jobs"] = answer
            assert await world.refresh() == []
        world.yubal.set_job("downloading", progress=50)
        assert get_texts(await world.refresh()) == [f"{HEADER}\n\n⬇️ Downloading… 50%"]

    run(scenario)
    assert caplog.text.count("The downloads cannot be followed") == 1


def test_new_downloads_are_not_lost():
    async def scenario(world):
        await world.tap(f"get:v:{VIDEO}")
        world.yubal.set_job("downloading", progress=50)

        # The second download starts while Yubal is giving the list of the jobs.
        refresh = asyncio.create_task(world.bot.follower.refresh())
        await asyncio.sleep(0)
        message = {**CARD, "message_id": 6}
        update = Update.de_json(
            {"update_id": 1, "message": message}, world.application.bot
        )
        await world.bot.follower.follow(update.message, "another-job")
        await refresh
        assert not any(cards.LOST_TEXT in text for text in get_texts(world.pop()))

        assert get_texts(await world.refresh()) == [f"{HEADER}\n\n{cards.LOST_TEXT}"]

    run(scenario)


def test_shared_stream_handles_snapshots_deltas_and_disconnect(monkeypatch):
    async def scenario(world):
        monkeypatch.setattr(follower, "POLL_INTERVAL", 0.02)
        job = {"url": TRACK_URL, "id": JOB_ID, "status": "downloading", "progress": 10}
        finished = {
            **job,
            "status": "completed",
            "library_import": {"status": "scanning"},
        }
        events = [
            {"type": "snapshot", "jobs": [job]},
            {"type": "updated", "job": finished},
        ]
        world.yubal.answers["GET /api/jobs/sse"] = httpx.Response(
            200,
            headers={"content-type": "text/event-stream; charset=utf-8"},
            text=": heartbeat\n\n"
            + "".join(f"data: {json.dumps(e)}\n\n" for e in events),
        )
        world.yubal.set_job("completed", library_import={"status": "verified"})
        await world.tap(f"get:v:{VIDEO}")
        await world.tap(f"get:v:{VIDEO}", {**CARD, "message_id": 6})
        await asyncio.wait_for(world.bot.follower.task, 1)
        assert world.yubal.calls.count("GET /api/jobs/sse") == 1
        assert world.yubal.calls.count("GET /api/jobs") == 1
        texts = get_texts(world.pop())
        assert sum("verified" in text for text in texts) == 2

    run(scenario)


def test_polling(monkeypatch):
    async def scenario(world):
        monkeypatch.setattr(follower, "POLL_INTERVAL", 0.02)
        world.yubal.set_job("downloading", progress=50)
        await world.tap(f"get:v:{VIDEO}")
        await world.tap(f"get:v:{VIDEO}", {**CARD, "message_id": 6})
        task = world.bot.follower.task
        await asyncio.sleep(0.2)
        assert not task.done()
        world.pop()
        world.yubal.set_job("completed")
        await asyncio.wait_for(task, 1)
        assert get_texts(world.pop()) == [f"{HEADER}\n\n✅ Done."] * 2

        # It starts again for another download.
        world.yubal.set_job("failed")
        await world.tap(f"get:v:{VIDEO}", {**CARD, "message_id": 7})
        await asyncio.wait_for(world.bot.follower.task, 1)
        assert "Failed" in world.pop()[-1][1]["text"]

    run(scenario)


# Starting and logging


@pytest.mark.parametrize("is_healthy", [True, False])
def test_post_init(is_healthy, caplog):
    async def scenario(world):
        if not is_healthy:
            error = httpx.ConnectError("http://me:pass@yubal")
            world.yubal.answers["GET /api/health"] = error
        await world.bot.post_init(world.application)
        assert world.pop() == []
        await world.bot.post_stop(world.application)

    caplog.set_level(logging.INFO)
    run(scenario)
    messages = [record.message for record in caplog.records]
    assert messages.count("Running as @example_bot.") == 1
    assert ("Yubal cannot be reached" in caplog.text) != is_healthy
    assert "pass" not in caplog.text


@pytest.mark.parametrize(
    "sec, status, has_key, level, text",
    [
        (None, None, False, "INFO", "Connected to Yubal."),
        (None, None, True, "WARNING", "this is Yubal, not yubal-sec"),
        (True, (False, True), False, "INFO", "which asks for no API key"),
        (True, (True, True), True, "INFO", "yubal-sec 0.11.0 with the API key"),
        (True, (True, False), True, "WARNING", "refused the API key"),
        (True, (True, False), False, "WARNING", "asks for an API key"),
    ],
)
def test_post_init_tells_yubal_from_yubal_sec(
    sec, status, has_key, level, text, caplog
):
    async def scenario(world):
        if sec:
            world.yubal.answers["GET /api/sec"] = (
                200,
                {"ok": True, "name": "yubal-sec", "version": "0.11.0"},
            )
            world.yubal.answers["GET /api/auth/status"] = (
                200,
                {"auth_enabled": status[0], "authenticated": status[1]},
            )
        world.bot.yubal.has_key = has_key
        await world.bot.post_init(world.application)
        await world.bot.post_stop(world.application)

    caplog.set_level(logging.INFO)
    run(scenario)
    records = [record for record in caplog.records if text in record.message]
    assert [record.levelname for record in records] == [level]
    assert "yubal_KEY" not in caplog.text


# Setup


def run_setup(errors=None, server=None, **settings):
    """Set up the bot. If a server is given, it is a FakeYubal the setup may ask."""

    async def start():
        request = FakeTelegram()
        request.errors = errors or {}
        config = Config("2:TOKEN", frozenset({1, GROUP_ID}), "http://yubal", **settings)
        client = None
        if server:
            transport = httpx.MockTransport(server)
            client = Yubal("http://yubal", transport=transport)
        async with telegram.Bot(
            "2:TOKEN", request=request, get_updates_request=FakeTelegram()
        ) as bot:
            try:
                return await set_up(bot, config, client), request.calls
            finally:
                if client:
                    await client.close()

    return asyncio.run(start())


def sent_photo(calls):
    """The bytes of the photo sent to Telegram, if any."""
    for endpoint, parameters in calls:
        if endpoint == "setMyProfilePhoto":
            [photo] = parameters["uploads"]
            return photo
    return None


def test_setup_by_default():
    is_successful, calls = run_setup()
    assert is_successful
    assert [endpoint for endpoint, _ in calls] == [
        "setMySettings",
        "deleteMyCommands",
        "setMyCommands",
    ]
    assert calls[0][1] == {
        "can_join_groups": False,
        "can_read_all_group_messages": False,
    }
    assert calls[2][1]["scope"] == {"type": "chat", "chat_id": 1}


def test_setup(tmp_path):
    photo = tmp_path / "photo.jpg"
    photo.write_bytes(b"\xff\xd8\xff")
    is_successful, calls = run_setup(
        bot_name="Old",
        bot_photo=str(photo),
        allow_groups=True,
        read_group_messages=True,
    )
    assert is_successful
    endpoints = [endpoint for endpoint, _ in calls]
    assert "setMyName" not in endpoints  # It is already the same.
    assert "setMyProfilePhoto" in endpoints
    assert (
        "setMySettings",
        {
            "can_join_groups": True,
            "can_read_all_group_messages": True,
        },
    ) in calls
    scopes = [p["scope"]["chat_id"] for e, p in calls if e == "setMyCommands"]
    assert set(scopes) == {1, GROUP_ID}


@pytest.mark.parametrize("content", [None, b"\x89PNG"])
def test_setup_with_a_wrong_photo(content, tmp_path, caplog):
    photo = tmp_path / "photo"
    if content:
        photo.write_bytes(content)
    is_successful, calls = run_setup(bot_photo=str(photo))
    assert not is_successful
    assert "The photo could not be updated" in caplog.text
    endpoints = [endpoint for endpoint, _ in calls]
    assert "setMyProfilePhoto" not in endpoints
    assert "setMyCommands" in endpoints


def test_setup_with_a_new_name_and_the_logo_of_yubal():
    logo = Path(bot_module.__file__).with_name("logo.jpg")
    is_successful, calls = run_setup(bot_name="yubal", bot_photo=str(logo))
    assert is_successful
    assert ("setMyName", {"name": "yubal"}) in calls
    assert "setMyProfilePhoto" in [endpoint for endpoint, _ in calls]


@pytest.mark.parametrize("is_sec", [False, True])
def test_setup_with_the_default_logo(is_sec, caplog):
    server = FakeYubal()
    if is_sec:
        server.answers["GET /api/sec"] = (200, {"ok": True, "name": "yubal-sec"})
        # It asks for a key, but tells what it is all the same.
        server.answers["GET /api/auth/status"] = (
            200,
            {"auth_enabled": True, "authenticated": False},
        )
    caplog.set_level(logging.INFO)
    is_successful, calls = run_setup(server=server, bot_photo="default")
    assert is_successful
    assert server.calls[:2] == ["GET /api/health", "GET /api/sec"]
    logo = "logo-sec.jpg" if is_sec else "logo.jpg"
    assert sent_photo(calls) == Path(bot_module.__file__).with_name(logo).read_bytes()
    assert f"The server is {'yubal-sec' if is_sec else 'Yubal'}" in caplog.text


@pytest.mark.parametrize("name", ["yubal", "yubal-sec"])
def test_setup_with_a_chosen_logo(name):
    server = FakeYubal()
    is_successful, calls = run_setup(server=server, bot_photo=name)
    assert is_successful
    assert server.calls == []  # It is not asked.
    logo = "logo-sec.jpg" if name == "yubal-sec" else "logo.jpg"
    assert sent_photo(calls) == Path(bot_module.__file__).with_name(logo).read_bytes()


def test_setup_with_the_default_logo_and_no_yubal(caplog):
    server = FakeYubal()
    server.answers["GET /api/health"] = httpx.ConnectError("http://yubal")
    is_successful, calls = run_setup(server=server, bot_photo="default")
    assert not is_successful
    assert "The photo could not be updated: the logo cannot be chosen" in caplog.text
    endpoints = [endpoint for endpoint, _ in calls]
    assert "setMyProfilePhoto" not in endpoints
    assert "setMyCommands" in endpoints


@pytest.mark.parametrize(
    "photo, asks_yubal",
    [(None, False), ("default", True), ("yubal-sec", False), ("x.jpg", False)],
)
def test_yubal_is_asked_only_for_the_default_logo(photo, asks_yubal, monkeypatch):
    clients = []

    class FakeBot:
        def __init__(self, token):
            pass

        async def __aenter__(self):
            return self

        async def __aexit__(self, *args):
            pass

    async def fake_set_up(bot, config, yubal=None):
        clients.append(yubal)
        return True

    monkeypatch.setattr(bot_module.telegram, "Bot", FakeBot)
    monkeypatch.setattr(bot_module, "set_up", fake_set_up)
    config = Config("2:TOKEN", frozenset({1}), "http://yubal", bot_photo=photo)
    assert asyncio.run(bot_module.run_setup(config))
    [client] = clients
    assert (client is not None) is asks_yubal
    if client:
        assert client.client.is_closed


@pytest.mark.parametrize("name", ["logo.jpg", "logo-sec.jpg"])
def test_logos_are_jpegs(name):
    logo = Path(bot_module.__file__).with_name(name).read_bytes()
    assert logo.startswith(b"\xff\xd8\xff")


def test_setup_errors():
    error = {"error_code": 400, "description": "Bad Request"}
    # The user may not have started the bot yet.
    assert run_setup({"setMyCommands": [error]})[0]
    assert not run_setup({"setMySettings": [error]})[0]


def test_secrets_are_redacted_in_logs():
    try:
        raise InvalidToken("The token `1:SECRET` was rejected by the server.")
    except InvalidToken as error:
        info = (type(error), error, error.__traceback__)

    record = logging.LogRecord(
        "name", logging.ERROR, "path", 1, "url: %s", ("/bot1:SECRET/PASS",), info
    )
    formatter = RedactingFormatter("%(message)s", ("1:SECRET", "PASS"))
    output = formatter.format(record)
    assert "url: /bot<secret>/<secret>" in output
    assert "The token `<secret>` was rejected" in output
    assert "SECRET" not in output


def test_rejected_token(monkeypatch):
    def run_polling(*_, **__):
        raise InvalidToken("The token `1:SECRET` was rejected by the server.")

    monkeypatch.setattr("sys.argv", ["bot", "-t", "1:SECRET", "-u", "1"])
    monkeypatch.setattr(bot_module.Application, "run_polling", run_polling)

    with pytest.raises(SystemExit, match="^The bot token was rejected by Telegram.$"):
        bot_module.main()


def test_library_commands_detect_features_on_old_and_new_servers():
    async def scenario(world):
        (text,) = get_texts(await world.send("/status"))
        assert "Yubal" in text
        for cmd in ("/library", "/rescan"):
            assert "unavailable" in get_texts(await world.send(cmd))[0]
        assert not any("/api/library" in call for call in world.yubal.calls)

        world.yubal.answers.update(
            {
                "GET /api/sec": (
                    200,
                    {
                        "ok": True,
                        "version": "2.0",
                        "features": [
                            "library_import_status",
                            "library_stats",
                            "library_rescan",
                        ],
                    },
                ),
                "GET /api/auth/status": (200, {"authenticated": True}),
                "GET /api/library/status": (
                    200,
                    {
                        "enabled": True,
                        "status": "scanning",
                        "pending": True,
                        "revision": 11,
                    },
                ),
                "GET /api/library/stats": (
                    200,
                    {
                        "tracks": 55,
                        "artists": 2,
                        "albums": 5,
                        "missing": 3,
                        "without_lyrics": 14,
                        "without_cover": 9,
                    },
                ),
                "POST /api/library/rescan": (202, {}),
            }
        )
        (status,) = get_texts(await world.send("/status"))
        assert (
            "2.0" in status
            and "scanning" in status
            and "11" in status
            and "pending" in status
        )
        (stats,) = get_texts(await world.send("/library"))
        assert all(
            text in stats
            for text in (
                "55 tracks",
                "2 artists",
                "5 albums",
                "3 missing",
                "14 without lyrics",
                "9 without cover",
            )
        )
        assert "requested" in get_texts(await world.send("/rescan"))[0]

    run(scenario)


async def enable_features(world, *features):
    world.yubal.answers.update(
        {
            "GET /api/sec": (200, {"ok": True, "features": features}),
            "GET /api/auth/status": (200, {"authenticated": True}),
        }
    )
    await world.bot.post_init(world.application)


def test_partial_results_are_followed_through_library_verification():
    async def scenario(world):
        await enable_features(
            world, "job_retry", "library_changes", "library_import_status"
        )
        await world.tap(f"get:v:{VIDEO}")
        details = {
            "download_stats": {"success": 2, "failed": 1},
            "outcome": "partial",
            "playlist_preserved": True,
            "retryable_tracks": 1,
            "library_changes": {
                "audio": 2,
                "playlists": 0,
                "lyrics": 1,
                "covers": 3,
                "metadata": 4,
            },
        }
        world.yubal.set_job(
            "completed", **details, library_import={"status": "pending"}
        )
        ((_, result),) = await world.refresh()
        text = result["text"].lower()
        assert all(
            term in text
            for term in [
                "partial",
                "playlist preserved",
                "2 downloaded",
                "1 failed",
                "pending",
                "audio 2",
                "lyrics 1",
                "covers 3",
                "metadata 4",
            ]
        )
        assert "✅" not in text
        assert get_keyboard(result)[0][0]["callback_data"] == f"retry:{JOB_ID}"
        link = "https://music.example/app/#/playlist/abc/show"
        world.yubal.set_job(
            "completed",
            **details,
            library_import={"status": "verified", "verified_tracks": 2, "url": link},
        )
        ((_, result),) = await world.refresh()
        assert "verified" in result["text"].lower() and "2 tracks" in result["text"]
        assert link not in str(result)  # opt-in only
        assert not world.bot.follower.followed

    run(scenario)


@pytest.mark.parametrize(
    "base, group, shown",
    [
        ("https://music.example", False, True),
        ("https://music.example/path", True, False),
        ("http://music.example", False, False),
        ("https://user:pass@music.example", False, False),
        ("https://music.example?token=unsafe", False, False),
        ("javascript:alert(1)", False, False),
        ("https://[bad", False, False),
    ],
)
def test_verified_links_only_on_private_opted_in_cards(base, group, shown):
    async def scenario(_):
        world = World(allow_groups=True, show_links=True)
        async with world.application:
            await enable_features(world, "library_import_status")
            link = base + "/app/#/playlist/abc/show"
            chat = {"id": GROUP_ID, "type": "supergroup"} if group else CARD["chat"]
            await world.tap(f"get:v:{VIDEO}", {**CARD, "chat": chat})
            world.yubal.set_job(
                "completed", library_import={"status": "verified", "url": link}
            )
            ((_, result),) = await world.refresh()
            if shown:
                assert get_keyboard(result) == [
                    [{"text": "Open in Navidrome", "url": link}]
                ]
            else:
                assert get_keyboard(result) is None and link not in str(result)

    run(scenario)


def test_scan_timeout_keeps_the_download_summary(monkeypatch):
    async def scenario(world):
        monkeypatch.setattr(follower, "IMPORT_TIMEOUT", 0)
        await world.tap(f"get:v:{VIDEO}")
        world.yubal.set_job("completed", library_import={"status": "scanning"})
        (text,) = get_texts(await world.refresh())
        assert "Done" in text and "/status" in text
        assert not world.bot.follower.followed

    run(scenario)


def test_retry_lists_only_retryable_jobs_and_follows_a_fresh_job():
    async def scenario(world):
        (error,) = get_texts(await world.send("/retry"))
        assert "unavailable" in error
        await enable_features(world, "job_retry")
        world.yubal.set_job("failed", retryable_tracks=2, content_info=TRACK)
        ((_, result),) = await world.send("/retry")
        action = get_keyboard(result)[0][0]
        assert "Song" in action["text"] and "2" in action["text"]
        endpoint = f"POST /api/jobs/{JOB_ID}/retry"
        world.yubal.answers[endpoint] = (201, {"id": "new"})
        await asyncio.gather(
            world.tap(action["callback_data"]), world.tap(action["callback_data"])
        )
        assert world.yubal.calls.count(endpoint) == 1
        world.yubal.answers["GET /api/jobs"] = (
            200,
            {"jobs": [{"id": "new", "status": "completed", "url": TRACK_URL}]},
        )
        (text,) = get_texts(await world.refresh())
        assert "Done" in text
        assert "nothing" in get_texts(await world.send("/retry"))[0].lower()
        await world.tap("retry:../x")
        assert "POST /api/jobs/../x/retry" not in world.yubal.calls

    run(scenario)


def test_smart_presets_are_feature_gated_and_preserve_existing_choices():
    async def scenario(world):
        endpoint = "GET /api/subscriptions"
        sub = {**SUB, "smart_playlists": ["favorites"]}
        world.yubal.answers[endpoint] = (200, {"items": [sub]})
        _, (_, result) = await world.tap(f"manage:{JOB_ID}")
        assert "Favorites" not in str(get_keyboard(result))
        await world.send(f"/subscribe {LIST_URL} favorites")
        assert not any(isinstance(c, tuple) for c in world.yubal.calls)

        await enable_features(world, "smart_playlists")
        await world.send(f"/subscribe {LIST_URL} never_played rediscover")
        assert (
            "POST /api/subscriptions",
            {"url": LIST_URL, "smart_playlists": ["never_played", "rediscover"]},
        ) in world.yubal.calls
        _, (_, result) = await world.tap(f"manage:{JOB_ID}")
        assert "Favorites" in str(get_keyboard(result))
        assert all(len(action.encode()) <= 64 for action in actions(result))
        add = next(action for action in actions(result) if "never_played" in action)
        world.yubal.answers[f"PATCH {SUB_PATH}"] = (
            200,
            {**sub, "smart_playlists": ["favorites", "never_played"]},
        )
        _, (_, updated) = await world.tap(add)
        assert (
            f"PATCH {SUB_PATH}",
            {"smart_playlists": ["favorites", "never_played"]},
        ) in world.yubal.calls
        assert add not in actions(updated)
        before = world.yubal.calls.copy()
        await world.tap(add.replace("never_played", "unsafe"))
        await world.send(f"/subscribe {LIST_URL} unsafe")
        await world.send("/subscribe https://example.com/playlist?list=abc favorites")
        assert world.yubal.calls == before

    run(scenario)


def test_stream_applies_live_import_updates_without_polling(monkeypatch):
    class LiveStream(httpx.AsyncByteStream):
        closed = False

        async def __aiter__(self):
            job = {"url": TRACK_URL, "id": JOB_ID, "status": "completed"}
            for kind, status in (("snapshot", "pending"), ("updated", "verified")):
                job["library_import"] = {"status": status}
                event = (
                    {"type": kind, "jobs": [job]}
                    if kind == "snapshot"
                    else {"type": kind, "job": job}
                )
                yield f"data: {json.dumps(event)}\r\n\r\n".encode()
                await asyncio.sleep(0.06)
            await asyncio.Event().wait()

        async def aclose(self):
            self.closed = True

    async def scenario(world):
        monkeypatch.setattr(follower, "POLL_INTERVAL", 0.01)
        stream = LiveStream()
        world.yubal.answers["GET /api/jobs/sse"] = httpx.Response(
            200, headers={"content-type": "text/event-stream"}, stream=stream
        )
        await world.tap(f"get:v:{VIDEO}")
        await asyncio.wait_for(world.bot.follower.task, 1)
        texts = get_texts(world.pop())
        assert "pending" in texts[0] and "verified" in texts[-1]
        assert "GET /api/jobs" not in world.yubal.calls
        assert stream.closed

    run(scenario)


def test_setup_commands_are_scoped_by_permission():
    ok, calls = run_setup(allow_groups=True, admin_users=frozenset({1}))
    assert ok
    menus = {
        p["scope"]["chat_id"]: {command["command"] for command in p["commands"]}
        for endpoint, p in calls
        if endpoint == "setMyCommands"
    }
    assert {"retry", "status", "library"} <= menus[GROUP_ID]
    privileged = {"clear", "stopall", "rescan", "subscriptions", "subscribe", "sync"}
    assert privileged <= menus[1] and not privileged & menus[GROUP_ID]


def test_status_distinguishes_scan_outage_from_yubal_outage():
    async def scenario(world):
        await enable_features(world, "library_import_status")
        world.yubal.answers["GET /api/library/status"] = (
            503,
            {"message": "Do not relay upstream diagnostics"},
        )
        (text,) = get_texts(await world.send("/status"))
        assert "reachable" in text and "unavailable" in text
        assert "upstream" not in text
        world.yubal.answers["GET /api/auth/status"] = (
            200,
            {"auth_enabled": True, "authenticated": False},
        )
        world.yubal.calls.clear()
        (text,) = get_texts(await world.send("/status"))
        assert "API key" in text
        assert "GET /api/library/status" not in world.yubal.calls

    run(scenario)


def test_import_can_recover_after_a_worker_retry():
    async def scenario(world):
        await world.tap(f"get:v:{VIDEO}")
        world.yubal.set_job("completed", library_import={"status": "failed"})
        (text,) = get_texts(await world.refresh())
        assert "import failed" in text and "Done" in text
        world.yubal.set_job("completed", library_import={"status": "scanned"})
        (text,) = get_texts(await world.refresh())
        assert "scanned" in text and "verified" not in text
        assert not world.bot.follower.followed

    run(scenario)


def test_retry_does_not_count_tracks_outside_the_retry_as_skipped():
    async def scenario(world):
        await world.tap(f"get:v:{VIDEO}")
        world.yubal.set_job(
            "completed",
            download_stats={"success": 2, "skipped_by_reason": {"not_requested": 40}},
        )
        (text,) = get_texts(await world.refresh())
        assert "✅ Done: 2 downloaded." in text
        assert "skipped" not in text

    run(scenario)


def check_rendered_message(parameters):
    """Check Telegram limits on the visible text and the wire representation."""
    body = ElementTree.fromstring(f"<body>{parameters['text']}</body>")
    assert all(node.tag in {"body", "a", "b", "code"} for node in body.iter())
    text = "".join(body.itertext())
    assert 0 < len(text.encode("utf-16-le")) // 2 <= 4096
    for row in get_keyboard(parameters) or []:
        for button in row:
            if "callback_data" in button:
                assert 0 < len(button["callback_data"].encode()) <= 64
    return text


def test_long_unicode_queue_renders_and_hides_internal_fields():
    async def scenario(world):
        title = "🎵<&>🎧" * 100
        job = {
            "id": "j" * 48,
            "url": LIST_URL,
            "status": "completed",
            "content_info": {**PLAYLIST, "title": title, "artist": title},
            "outcome": "partial",
            "playlist_preserved": True,
            "retryable_tracks": 2,
            "retryable_ids": ["hidden-id"],
            "library_changes": {
                k: 10000 for k in ("audio", "metadata", "covers", "lyrics", "playlists")
            },
            "library_import": {
                "status": "verified",
                "verified_tracks": 10000,
                "url": "https://music.example/app/#/playlist/hidden-id/show",
            },
            "download_stats": {
                "success": 123,
                "failed": 2,
                "skipped_by_reason": {"file_exists": 912, "hidden-key": 2},
            },
        }
        await enable_features(world, "job_retry")
        world.yubal.answers["GET /api/jobs"] = (200, {"jobs": [job] * 200})
        ((_, result),) = await world.send("/queue")
        text = check_rendered_message(result)
        assert "🎵<&>🎧" in text and "more." in text
        assert "hidden" not in str(result) and "music.example" not in str(result)
        ((_, retries),) = await world.send("/retry")
        check_rendered_message(retries)
        assert len(actions(retries)) == 10

    run(scenario)


@pytest.mark.parametrize(
    "admin,group", [(True, False), (False, False), (True, True), (False, True)]
)
def test_retry_link_visibility_and_admin_menu(admin, group):
    async def scenario(_):
        world = World(
            allow_groups=True,
            admin_users=frozenset({1}) if admin else frozenset(),
            show_links=True,
        )
        async with world.application:
            await enable_features(
                world, "job_retry", "library_import_status", "smart_playlists"
            )
            chat = {"id": GROUP_ID, "type": "supergroup"} if group else CARD["chat"]
            ((_, result),) = await world.send("/help", chat=chat)
            assert ("/subscriptions" in check_rendered_message(result)) == (
                admin and not group
            )
            world.yubal.answers["GET /api/subscriptions"] = (
                200,
                {"items": [{**SUB, "name": "🎧 <b>A & B</b>"}]},
            )
            panel = await world.send("/subscriptions", chat=chat)
            if admin and not group:
                check_rendered_message(panel[0][1])
                _, (_, detail) = await world.tap(actions(panel[0][1])[0])
                assert "🎧 <b>A & B</b>" in check_rendered_message(detail)
            else:
                assert panel == []
            world.yubal.answers[f"POST /api/jobs/{JOB_ID}/retry"] = (
                201,
                {"id": JOB_ID},
            )
            await world.send(f"/retry {JOB_ID}", chat=chat)
            url = "https://music.example/app/#/playlist/public/show"
            world.yubal.set_job(
                "completed", library_import={"status": "verified", "url": url}
            )
            ((_, result),) = await world.refresh()
            check_rendered_message(result)
            assert (url in str(result)) == (not group)
            assert url not in result["text"]
            assert result["link_preview_options"] == {"is_disabled": True}
            await world.bot.post_stop(world.application)

    run(scenario)


def test_edit_rate_coalesces_bursts_without_losing_verification(monkeypatch):
    async def scenario(world):
        now = 0
        monkeypatch.setattr(follower, "time", SimpleNamespace(monotonic=lambda: now))
        monkeypatch.setattr(follower, "EDIT_INTERVAL", 5)
        await world.tap(f"get:v:{VIDEO}")
        times = []
        for tick in range(1, 21):
            now = tick / 2
            if tick < 14:
                world.yubal.set_job("downloading", progress=tick * 7)
            else:
                state = "scanning" if tick < 17 else "verified"
                world.yubal.set_job("completed", library_import={"status": state})
            for action, result in await world.refresh():
                assert action == "editMessageText"
                times.append((now, check_rendered_message(result)))
        assert [time for time, _ in times] == [5, 10]
        assert "70%" in times[0][1]
        assert "verified" in times[1][1]

    run(scenario)


def test_queue_hides_private_parameters_and_unrecognized_urls():
    async def scenario(world):
        world.yubal.answers["GET /api/jobs"] = (
            200,
            {
                "jobs": [
                    {
                        "id": "a",
                        "status": "pending",
                        "url": f"{TRACK_URL}&token=hidden",
                    },
                    {
                        "id": "b",
                        "status": "failed",
                        "url": "https://user:hidden@music.example/path",
                    },
                ]
            },
        )
        ((_, result),) = await world.send("/queue")
        assert TRACK_URL in result["text"]
        assert "hidden" not in str(result) and "music.example" not in str(result)
        assert result["link_preview_options"] == {"is_disabled": True}

    run(scenario)


def test_stop_alert_fits_telegram_with_non_bmp_characters():
    async def scenario(world):
        world.yubal.answers[f"POST /api/jobs/{JOB_ID}/cancel"] = (
            502,
            {"message": "🎧" * 250},
        )
        ((_, result),) = await world.tap(f"stop:{JOB_ID}")
        assert result["show_alert"]
        assert len(result["text"].encode("utf-16-le")) // 2 <= 200

    run(scenario)
