# This file is a part of yubal-telegram-bot
#
# Copyright (c) 2026 Hearot
# SPDX-License-Identifier: MIT

"""A client for the API of Yubal."""

from collections.abc import Iterator
from contextlib import contextmanager
from dataclasses import dataclass, field
from typing import Any

import httpx

TIMEOUT = 10  # in seconds
YOUTUBE_TIMEOUT = 30  # in seconds, for the requests that make Yubal call YouTube
MAX_MESSAGE_LENGTH = 300

ACTIVE_STATUSES = {"pending", "fetching_info", "downloading", "importing"}
FINAL_STATUSES = {"completed", "failed", "cancelled"}

UNREACHABLE_TEXT = "Yubal cannot be reached."
UNEXPECTED_TEXT = "Yubal gave an unexpected answer."


class YubalError(Exception):
    """Something went wrong. Its message is shown to the user.

    The code is the one given by Yubal, such as "queue_full", if there is any.
    """

    def __init__(self, message: str, code: str | None = None) -> None:
        super().__init__(message)
        self.code = code


@dataclass(frozen=True)
class Info:
    """What a link points to."""

    kind: str  # "track", "album" or "playlist"
    title: str
    artist: str
    year: int | None = None
    track_count: int | None = None


@dataclass(frozen=True)
class Stats:
    """How many tracks of a job were downloaded."""

    success: int = 0
    failed: int = 0
    skipped: dict[str, int] = field(default_factory=dict)  # by reason


@dataclass(frozen=True)
class Job:
    """A download."""

    id: str
    url: str
    status: str
    progress: float = 0  # from 0 to 100
    info: Info | None = None
    stats: Stats | None = None

    @property
    def is_final(self) -> bool:
        return self.status in FINAL_STATUSES


class Yubal:
    """A Yubal server."""

    def __init__(
        self,
        url: str,
        auth: tuple[str, str] | None = None,
        transport: httpx.AsyncBaseTransport | None = None,
    ) -> None:
        self.client = httpx.AsyncClient(
            base_url=url, auth=auth, transport=transport, timeout=TIMEOUT
        )

    async def close(self) -> None:
        await self.client.aclose()

    async def check_health(self) -> None:
        """Raise an exception if Yubal does not work."""
        await self._request("GET", "/api/health")

    async def get_info(self, url: str) -> Info:
        """Get the title of a link, and so on."""
        data = await self._request(
            "GET", "/api/info", params={"url": url}, timeout=YOUTUBE_TIMEOUT
        )

        with _parsing():
            return _parse_info(data)

    async def create_job(self, url: str) -> str:
        """Start downloading a link, then return the ID of the job."""
        data = await self._request("POST", "/api/jobs", json={"url": url})

        with _parsing():
            return str(data["id"])

    async def get_jobs(self) -> list[Job]:
        """Get the jobs, from the oldest to the newest."""
        data = await self._request("GET", "/api/jobs")

        with _parsing():
            return [_parse_job(job) for job in data["jobs"]]

    async def cancel_job(self, job_id: str) -> None:
        """Stop a job."""
        await self._request("POST", f"/api/jobs/{job_id}/cancel")

    async def clear_jobs(self) -> int:
        """Forget the jobs that ended, then return how many they were."""
        data = await self._request("DELETE", "/api/jobs")

        with _parsing():
            return int(data["cleared"])

    async def subscribe(self, url: str) -> None:
        """Keep a playlist up to date."""
        await self._request(
            "POST", "/api/subscriptions", json={"url": url}, timeout=YOUTUBE_TIMEOUT
        )

    async def _request(self, method: str, path: str, **kwargs: Any) -> dict[str, Any]:
        try:
            response = await self.client.request(method, path, **kwargs)
        except httpx.HTTPError:
            # It may contain the URL of Yubal, which is not to be shown.
            raise YubalError(UNREACHABLE_TEXT) from None

        try:
            data = response.json()
        except ValueError:
            data = None

        if not response.is_success:
            raise _parse_error(response.status_code, data)
        if not isinstance(data, dict):
            raise YubalError(UNEXPECTED_TEXT)

        return data


@contextmanager
def _parsing() -> Iterator[None]:
    """Turn the errors due to an answer of the wrong shape into a YubalError."""
    try:
        yield
    except (AttributeError, LookupError, TypeError, ValueError):
        raise YubalError(UNEXPECTED_TEXT) from None


def _parse_info(data: dict[str, Any]) -> Info:
    return Info(
        kind=str(data["kind"]),
        title=str(data["title"]),
        artist=str(data["artist"]),
        year=data.get("year"),
        track_count=data.get("track_count"),
    )


def _parse_job(data: dict[str, Any]) -> Job:
    info, stats = data.get("content_info"), data.get("download_stats")

    return Job(
        id=str(data["id"]),
        url=str(data["url"]),
        status=str(data["status"]),
        progress=float(data.get("progress") or 0),
        info=_parse_info(info) if info else None,
        stats=Stats(
            success=int(stats.get("success", 0)),
            failed=int(stats.get("failed", 0)),
            skipped={
                str(reason): int(count)
                for reason, count in (stats.get("skipped_by_reason") or {}).items()
            },
        )
        if stats
        else None,
    )


def _parse_error(status_code: int, data: Any) -> YubalError:
    """Find the message of an error, which may come from a reverse proxy, too."""
    message, code = None, None

    if isinstance(data, dict):
        message, code = data.get("message"), data.get("error")
        detail = data.get("detail")

        if not message and isinstance(detail, list):  # from FastAPI
            message = "; ".join(
                str(error["msg"])
                for error in detail
                if isinstance(error, dict) and "msg" in error
            )
        elif not message:
            message = detail

    if not isinstance(message, str) or not message:
        message = f"Yubal answered with the HTTP error {status_code}."

    return YubalError(message[:MAX_MESSAGE_LENGTH], code)
