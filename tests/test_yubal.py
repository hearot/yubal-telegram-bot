"""Check how the answers of Yubal are understood."""

import asyncio
import json

import httpx
import pytest

from yubal_telegram_bot import yubal
from yubal_telegram_bot.yubal import Info, Job, Stats, Yubal, YubalError

URL = "https://music.youtube.com/watch?v=abcdEFGH-_0"

# Taken from Yubal 0.10.0.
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
