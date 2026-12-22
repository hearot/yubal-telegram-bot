"""Check how the answers of Yubal are understood."""

import asyncio
import json

import httpx
import pytest

from yubal_telegram_bot import yubal
from yubal_telegram_bot.yubal import Info, Job, Server, Stats, Yubal, YubalError

URL = "https://music.youtube.com/watch?v=abcdEFGH-_0"

# Taken from Yubal 0.11.0.
INFO = {
    "title": "A COLD PLAY",
    "artist": "The Kid LAROI",
    "year": None,
    "track_count": None,
    "playlist_id": "abcdEFGH-_0",
    "url": URL,
    "thumbnail_url": "https://i.ytimg.com/vi/abcdEFGH-_0/hq720.jpg",
    "audio_codec": None,
    "audio_bitrate": None,
    "kind": "track",
}
JOB = {
    "id": "0e264398-80c5-41b4-9684-174c4c5fc039",
    "url": URL,
    "audio_format": "opus",
    "max_items": None,
    "subscription_id": None,
    "source": "manual",
    "status": "completed",
    "progress": 100.0,
    "content_info": {**INFO, "year": 2025, "track_count": 1, "audio_codec": "OPUS"},
    "download_stats": {
        "success": 0,
        "failed": 0,
        "skipped_by_reason": {"file_exists": 1},
    },
    "created_at": "2026-01-01T00:00:00.195870Z",
    "started_at": "2026-01-01T00:00:00.196728Z",
    "completed_at": "2026-01-01T00:00:01.563619Z",
}
NEW_JOB = {**JOB, "status": "pending", "progress": 0.0} | dict.fromkeys(
    ["content_info", "download_stats", "started_at", "completed_at"]
)


def call(method, *args, answer, **kwargs):
    """Call a method of the client, then return its result and the request."""
    requests = []

    def handle(request):
        requests.append(request)
        if isinstance(answer, Exception):
            raise answer
        return answer

    async def run():
        client = Yubal(
            "http://yubal.example/base", transport=httpx.MockTransport(handle), **kwargs
        )
        try:
            return await getattr(client, method)(*args)
        finally:
            await client.close()

    return asyncio.run(run()), *requests


def test_info():
    info, request = call("get_info", URL, answer=httpx.Response(200, json=INFO))
    assert info == Info("track", "A COLD PLAY", "The Kid LAROI")
    assert request.method == "GET"
    assert request.url.path == "/base/api/info"
    assert dict(request.url.params) == {"url": URL}
    assert request.extensions["timeout"]["read"] == 30


def test_create_job():
    answer = httpx.Response(201, json={"id": "x", "message": "Job created"})
    job_id, request = call("create_job", URL, answer=answer)
    assert job_id == "x"
    assert request.method == "POST"
    assert request.url.path == "/base/api/jobs"
    assert json.loads(request.content) == {"url": URL}


def test_get_jobs():
    answer = httpx.Response(200, json={"jobs": [JOB, NEW_JOB]})
    jobs, request = call("get_jobs", answer=answer)
    assert request.method == "GET"
    assert request.url.path == "/base/api/jobs"
    assert jobs == [
        Job(
            id=JOB["id"],
            url=URL,
            status="completed",
            progress=100,
            info=Info("track", "A COLD PLAY", "The Kid LAROI", 2025, 1),
            stats=Stats(skipped={"file_exists": 1}),
        ),
        Job(id=JOB["id"], url=URL, status="pending"),
    ]
    assert [job.is_final for job in jobs] == [True, False]


def test_cancel_job():
    answer = httpx.Response(200, json={"message": "Job cancelled"})
    _, request = call("cancel_job", "x-y", answer=answer)
    assert request.method == "POST"
    assert request.url.path == "/base/api/jobs/x-y/cancel"


def test_subscribe():
    _, request = call("subscribe", URL, answer=httpx.Response(201, json={"id": "x"}))
    assert request.method == "POST"
    assert request.url.path == "/base/api/subscriptions"
    assert json.loads(request.content) == {"url": URL}
    assert request.extensions["timeout"]["read"] == 30


def test_credentials():
    answer = httpx.Response(200, json={"status": "healthy"})
    _, request = call("check_health", answer=answer, auth=("me", "pass"))
    assert request.headers["Authorization"] == "Basic bWU6cGFzcw=="
    _, request = call("check_health", answer=answer)
    assert "Authorization" not in request.headers


@pytest.mark.parametrize(
    ("answer", "message", "code"),
    [
        (httpx.ConnectError("http://me:pass@x"), yubal.UNREACHABLE_TEXT, None),
        (httpx.ReadTimeout("http://me:pass@x"), yubal.UNREACHABLE_TEXT, None),
        (
            httpx.Response(409, json={"error": "queue_full", "message": "Full."}),
            "Full.",
            "queue_full",
        ),
        (
            httpx.Response(
                422, json={"detail": [{"msg": "Bad"}, {"msg": "Worse"}, "x", {}]}
            ),
            "Bad; Worse",
            None,
        ),
        (httpx.Response(404, json={"detail": "Not Found"}), "Not Found", None),
        (httpx.Response(500, text="Oops"), "HTTP error 500", None),
        (httpx.Response(500, json=["Oops"]), "HTTP error 500", None),
        (httpx.Response(500, json={"message": {"x": 1}}), "HTTP error 500", None),
        (httpx.Response(401, html="<html>"), "HTTP error 401", None),
        (httpx.Response(302, headers={"Location": "/login"}), "HTTP error 302", None),
        (httpx.Response(502, json={"message": "x" * 999}), "x" * 300, None),
        # The page shown by Yubal for the wrong paths
        (httpx.Response(200, html="<html>"), yubal.UNEXPECTED_TEXT, None),
        (httpx.Response(200, json=[]), yubal.UNEXPECTED_TEXT, None),
        (httpx.Response(200, json={}), yubal.UNEXPECTED_TEXT, None),
        (httpx.Response(200, json={"jobs": 1}), yubal.UNEXPECTED_TEXT, None),
        (httpx.Response(200, json={"jobs": [1]}), yubal.UNEXPECTED_TEXT, None),
        (
            httpx.Response(200, json={"jobs": [{**JOB, "progress": "x"}]}),
            yubal.UNEXPECTED_TEXT,
            None,
        ),
        (
            httpx.Response(200, json={"jobs": [{**JOB, "content_info": {"x": 1}}]}),
            yubal.UNEXPECTED_TEXT,
            None,
        ),
        (
            httpx.Response(
                200,
                json={
                    "jobs": [
                        {**JOB, "download_stats": {"skipped_by_reason": {"x": "<b>"}}}
                    ]
                },
            ),
            yubal.UNEXPECTED_TEXT,
            None,
        ),
    ],
)
def test_errors(answer, message, code):
    with pytest.raises(YubalError) as error:
        call("get_jobs", answer=answer)

    assert message in str(error.value)
    assert len(str(error.value)) <= yubal.MAX_MESSAGE_LENGTH
    assert error.value.code == code


# yubal-sec, the fork of Yubal with a login

SEC = {"ok": True, "name": "yubal-sec", "version": "0.11.0"}
NOT_FOUND = httpx.Response(404, json={"detail": "Not Found"})


def identify(answers, **kwargs):
    """Tell what a server that gives these answers, by path, is."""
    requests = []

    def handle(request):
        requests.append(request)
        answer = answers.get(request.url.path, NOT_FOUND)
        if isinstance(answer, Exception):
            raise answer
        return answer

    async def run():
        client = Yubal(
            "http://yubal.example", transport=httpx.MockTransport(handle), **kwargs
        )
        try:
            return await client.identify()
        finally:
            await client.close()

    return asyncio.run(run()), requests


def status(auth_enabled, authenticated):
    return httpx.Response(
        200,
        json={
            "auth_enabled": auth_enabled,
            "password_configured": auth_enabled,
            "authenticated": authenticated,
            "method": "api_key" if auth_enabled and authenticated else None,
        },
    )


@pytest.mark.parametrize(
    "answer",
    [
        NOT_FOUND,
        httpx.Response(404, text="Not Found"),
        httpx.Response(405, json={"detail": "Method Not Allowed"}),
        # The page of the web interface, served for the paths it does not know
        httpx.Response(200, text="<!doctype html><title>yubal</title>"),
        httpx.Response(200, json=[True]),
        httpx.Response(200, json={"ok": "true"}),
        httpx.Response(200, json={"status": "healthy"}),
        httpx.Response(401, json={"error": "login_required", "message": "x"}),
        httpx.Response(502, text="Bad Gateway"),
    ],
)
def test_yubal_is_not_taken_for_yubal_sec(answer):
    server, requests = identify({"/api/sec": answer})
    assert server == Server()
    assert not server.is_sec and not server.needs_key
    # It is asked nothing else that it does not know.
    assert [request.url.path for request in requests] == ["/api/sec"]


@pytest.mark.parametrize(
    "auth_enabled, authenticated, expected",
    [
        (True, True, Server(True, "0.11.0", needs_key=True, is_key_accepted=True)),
        (True, False, Server(True, "0.11.0", needs_key=True)),
        (False, True, Server(True, "0.11.0", is_key_accepted=True)),
    ],
)
def test_yubal_sec(auth_enabled, authenticated, expected):
    answers = {
        "/api/sec": httpx.Response(200, json=SEC),
        "/api/auth/status": status(auth_enabled, authenticated),
    }
    server, requests = identify(answers, api_key="yubal_KEY")
    assert server == expected
    assert [request.url.path for request in requests] == [
        "/api/sec",
        "/api/auth/status",
    ]
    assert requests[1].headers["Authorization"] == "Bearer yubal_KEY"


def test_yubal_sec_with_an_odd_status():
    # If it does not say, it is taken as closed: the warning is better than none.
    server, _ = identify({"/api/sec": httpx.Response(200, json={"ok": True})})
    assert server == Server(True, None, needs_key=True)


def test_unreachable_while_identifying():
    with pytest.raises(YubalError, match="cannot be reached"):
        identify({"/api/sec": httpx.ConnectError("http://me:pass@yubal")})


@pytest.mark.parametrize(
    "code, text",
    [
        ("login_required", "asks for an API key"),
        ("invalid_api_key", "refused the API key"),
    ],
)
def test_access_errors(code, text):
    # What yubal-sec says is for its web interface: "Log in, or send an API key."
    answer = httpx.Response(401, json={"error": code, "message": "Log in."})
    with pytest.raises(YubalError, match=text) as error:
        call("get_jobs", answer=answer)
    assert error.value.code == code


def test_other_unauthorized_errors_are_left_alone():
    # The cookies of YouTube expired: it is not about the API key.
    body = {"error": "authentication_required", "message": "Upload your cookies."}
    with pytest.raises(YubalError, match="Upload your cookies") as error:
        call("get_jobs", answer=httpx.Response(401, json=body))
    assert error.value.code == "authentication_required"


def test_key_is_sent_with_every_request():
    answer = httpx.Response(200, json={"jobs": []})
    _, request = call("get_jobs", answer=answer, api_key="yubal_KEY")
    assert request.headers["Authorization"] == "Bearer yubal_KEY"

    _, request = call(
        "get_jobs", answer=answer, api_key="yubal_KEY", auth=("me", "pass")
    )
    assert request.headers["X-API-Key"] == "yubal_KEY"
    assert request.headers["Authorization"].startswith("Basic ")

    _, request = call("get_jobs", answer=answer)
    assert "Authorization" not in request.headers
    assert "X-API-Key" not in request.headers


@pytest.mark.parametrize("error", [{"code": 401}, ["login_required"], 401, None])
def test_unauthorized_errors_of_a_reverse_proxy(error):
    body = {"error": error, "message": "Not for you."}
    with pytest.raises(YubalError, match="Not for you") as raised:
        call("get_jobs", answer=httpx.Response(401, json=body))
    assert raised.value.code is None


@pytest.mark.parametrize(
    "diagnostics",
    [
        "Failed reading https://user:PRIVATE@music.example/path",
        "Authorization: Bearer PRIVATE",
        "Diagnostic " + "x" * 280 + " PRIVATE_API_KEY",
        "Proxy login rejected for PRIVATE_PASSWORD",
    ],
)
def test_upstream_errors_do_not_expose_credentials_or_server_urls(diagnostics):
    answer = httpx.Response(
        502, json={"error": "upstream_api_error", "message": diagnostics}
    )
    with pytest.raises(YubalError) as error:
        call(
            "get_jobs",
            answer=answer,
            api_key="PRIVATE_API_KEY",
            auth=("proxy", "PRIVATE_PASSWORD"),
        )
    assert "PRIVATE" not in str(error.value)
    assert "music.example" not in str(error.value)
    assert error.value.code == "upstream_api_error"
