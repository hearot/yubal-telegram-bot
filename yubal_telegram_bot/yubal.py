# This file is a part of yubal-telegram-bot
#
# Copyright (c) 2026 Hearot
# SPDX-License-Identifier: MIT

"""A client for the API of Yubal."""

import json
import re
from collections.abc import AsyncIterator, Iterator
from contextlib import contextmanager
from dataclasses import dataclass, field
from typing import Any

import httpx

TIMEOUT = 10  # in seconds
YOUTUBE_TIMEOUT = 30  # in seconds, for the requests that make Yubal call YouTube
MAX_MESSAGE_LENGTH = 300

SMART_PRESETS = {
    "never_played": "Never played",
    "favorites": "Favorites",
    "rediscover": "Rediscover",
}

SUBSCRIPTION_ID = re.compile(r"[a-zA-Z0-9-]{1,36}")

ACTIVE_STATUSES = {"pending", "fetching_info", "downloading", "importing"}
FINAL_STATUSES = {"completed", "failed", "cancelled"}

UNREACHABLE_TEXT = "Yubal cannot be reached."
UNEXPECTED_TEXT = "Yubal gave an unexpected answer."
# yubal-sec, the fork of Yubal with a login, answers with these codes. What it
# says along with them is meant for the browser, not for who writes to a bot.
ACCESS_TEXTS = {
    "login_required": "Yubal asks for an API key, and the bot has none.",
    "invalid_api_key": "Yubal refused the API key of the bot.",
}


class YubalError(Exception):
    """Something went wrong. Its message is shown to the user.

    The code is the one given by Yubal, such as "queue_full", if there is any.
    """

    def __init__(self, message: str, code: str | None = None) -> None:
        super().__init__(message)
        self.code = code


@dataclass(frozen=True)
class Server:
    """What is at the URL of Yubal: Yubal itself, or yubal-sec."""

    is_sec: bool = False
    version: str | None = None  # of yubal-sec
    needs_key: bool = False  # Otherwise, everyone that reaches it may use it.
    is_key_accepted: bool = False
    features: frozenset[str] = frozenset()


@dataclass(frozen=True)
class LibraryStatus:
    enabled: bool
    status: str
    pending: bool
    revision: int


@dataclass(frozen=True)
class LibraryStats:
    tracks: int
    albums: int
    artists: int
    missing: int
    without_lyrics: int
    without_cover: int


@dataclass(frozen=True)
class Subscription:
    id: str
    name: str
    enabled: bool
    last_synced_at: str | None = None
    smart_playlists: tuple[str, ...] = ()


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
class LibraryImport:
    status: str
    verified_tracks: int | None = None
    url: str | None = field(default=None, repr=False)


@dataclass(frozen=True)
class Job:
    """A download."""

    id: str
    url: str
    status: str
    progress: float = 0  # from 0 to 100
    info: Info | None = None
    stats: Stats | None = None
    outcome: str | None = None
    playlist_preserved: bool = False
    retryable_tracks: int = 0
    library_changes: dict[str, int] = field(default_factory=dict)
    library_import: LibraryImport | None = None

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
        api_key: str | None = None,
    ) -> None:
        headers = {}

        if api_key and auth:
            # "Authorization" is taken by the password of the reverse proxy.
            headers["X-API-Key"] = api_key
        elif api_key:
            headers["Authorization"] = f"Bearer {api_key}"

        self.has_key = bool(api_key)
        self._secrets = tuple(value for value in (api_key, auth and auth[1]) if value)
        self.server: Server | None = None
        self.client = httpx.AsyncClient(
            base_url=url,
            auth=auth,
            headers=headers,
            transport=transport,
            timeout=TIMEOUT,
        )

    async def close(self) -> None:
        await self.client.aclose()

    async def check_health(self) -> None:
        """Raise an exception if Yubal does not work."""
        await self._request("GET", "/api/health")

    async def identify(self) -> Server:
        """Tell Yubal from yubal-sec, and whether the API key works.

        Yubal does not know the requests made here: whatever it answers to
        them, other than what yubal-sec does, means that it is Yubal.
        """
        answer = await self._probe("/api/sec")

        if not answer or answer.get("ok") is not True:
            self.server = Server()
            return self.server

        features = answer.get("features")
        version = answer.get("version")
        status = await self._probe("/api/auth/status") or {}

        self.server = Server(
            is_sec=True,
            version=version if isinstance(version, str) else None,
            needs_key=status.get("auth_enabled") is not False,
            is_key_accepted=status.get("authenticated") is True,
            features=frozenset(item for item in features if isinstance(item, str))
            if isinstance(features, list)
            else frozenset(),
        )
        return self.server

    async def require(self, feature: str) -> None:
        server = self.server or await self.identify()
        if feature not in server.features:
            raise YubalError("This feature is unavailable on this Yubal server.")

    async def library_status(self) -> LibraryStatus:
        await self.require("library_import_status")
        data = await self._request("GET", "/api/library/status")
        with _parsing():
            return LibraryStatus(
                enabled=data["enabled"] is True,
                status=str(data["status"]),
                pending=data["pending"] is True,
                revision=int(data["revision"]),
            )

    async def library_stats(self) -> LibraryStats:
        await self.require("library_stats")
        data = await self._request("GET", "/api/library/stats")
        with _parsing():
            return LibraryStats(
                tracks=int(data["tracks"]),
                albums=int(data["albums"]),
                artists=int(data["artists"]),
                missing=int(data["missing"]),
                without_lyrics=int(data["without_lyrics"]),
                without_cover=int(data["without_cover"]),
            )

    async def rescan(self) -> None:
        await self.require("library_rescan")
        await self._request("POST", "/api/library/rescan")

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

    async def job_events(self) -> AsyncIterator[dict[str, Job | None]]:
        """Yield job changes from the same authenticated client as the snapshots."""
        try:
            async with self.client.stream(
                "GET",
                "/api/jobs/sse",
                headers={"Accept": "text/event-stream"},
                timeout=httpx.Timeout(TIMEOUT, read=45),  # heartbeat every 30 s
            ) as response:
                if not response.is_success or not response.headers.get(
                    "content-type", ""
                ).startswith("text/event-stream"):
                    raise YubalError(UNEXPECTED_TEXT)
                lines = []
                async for line in response.aiter_lines():
                    if line.startswith("data:"):
                        lines.append(line[5:].lstrip())
                    elif not line and lines:
                        with _parsing():
                            data = json.loads("\n".join(lines))
                            lines.clear()
                            match data["type"]:
                                case "snapshot":
                                    changes = {
                                        job.id: job
                                        for job in map(_parse_job, data["jobs"])
                                    }
                                case "created" | "updated":
                                    job = _parse_job(data["job"])
                                    changes = {job.id: job}
                                case "deleted":
                                    changes = {str(data["jobId"]): None}
                                case "cleared":
                                    # Reconcile a clear against an authoritative snapshot.
                                    return
                                case _:
                                    continue
                        yield changes
        except httpx.HTTPError:
            raise YubalError(UNREACHABLE_TEXT) from None

    async def retry_job(self, job_id: str) -> str:
        await self.require("job_retry")
        data = await self._request("POST", f"/api/jobs/{job_id}/retry")
        with _parsing():
            return str(data["id"])

    async def cancel_job(self, job_id: str) -> None:
        """Stop a job."""
        await self._request("POST", f"/api/jobs/{job_id}/cancel")

    async def clear_jobs(self) -> int:
        """Forget the jobs that ended, then return how many they were."""
        data = await self._request("DELETE", "/api/jobs")

        with _parsing():
            return int(data["cleared"])

    async def subscribe(self, url: str, presets: tuple[str, ...] = ()) -> None:
        """Keep a playlist up to date."""
        payload: dict[str, Any] = {"url": url}
        if presets:
            await self.require("smart_playlists")
            payload["smart_playlists"] = list(presets)
        await self._request(
            "POST", "/api/subscriptions", json=payload, timeout=YOUTUBE_TIMEOUT
        )

    async def subscriptions(self) -> list[Subscription]:
        data = await self._request("GET", "/api/subscriptions")
        with _parsing():
            return [_parse_subscription(item) for item in data["items"]]

    async def get_subscription(self, id_: str) -> Subscription:
        for item in await self.subscriptions():
            if item.id == id_:
                return item
        raise YubalError("Subscription no longer exists.")

    async def set_preset(self, id_: str, preset: str, enabled: bool) -> Subscription:
        await self.require("smart_playlists")
        item = await self.get_subscription(id_)
        selected = set(item.smart_playlists)
        if enabled:
            selected.add(preset)
        else:
            selected.discard(preset)
        return await self._update_subscription(
            id_, {"smart_playlists": sorted(selected)}
        )

    async def set_enabled(self, id_: str, enabled: bool) -> Subscription:
        return await self._update_subscription(id_, {"enabled": enabled})

    async def _update_subscription(
        self, id_: str, fields: dict[str, Any]
    ) -> Subscription:
        data = await self._request("PATCH", f"/api/subscriptions/{id_}", json=fields)
        with _parsing():
            return _parse_subscription(data)

    async def unsubscribe(self, id_: str) -> None:
        await self._request("DELETE", f"/api/subscriptions/{id_}")

    async def sync(self, id_: str | None = None) -> list[str]:
        path = f"/api/subscriptions/{id_}/sync" if id_ else "/api/subscriptions/sync"
        data = await self._request("POST", path)
        with _parsing():
            ids = data["job_ids"]
            if not isinstance(ids, list) or not all(
                isinstance(id_, str) for id_ in ids
            ):
                raise YubalError(UNEXPECTED_TEXT)
            return ids

    async def _probe(self, path: str) -> dict[str, Any] | None:
        """Get what is at a path, or None if it is an error or not an object."""
        try:
            return await self._request("GET", path)
        except YubalError as error:
            if str(error) == UNREACHABLE_TEXT:
                raise
            return None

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
            raise _parse_error(response.status_code, data, self._secrets)
        if response.status_code == 204:
            return {}
        if not isinstance(data, dict):
            raise YubalError(UNEXPECTED_TEXT)

        return data


@contextmanager
def _parsing() -> Iterator[None]:
    """Turn the errors due to an answer of the wrong shape into a YubalError."""
    try:
        yield
    except (AttributeError, LookupError, OverflowError, TypeError, ValueError):
        raise YubalError(UNEXPECTED_TEXT) from None


def _parse_subscription(data: dict[str, Any]) -> Subscription:
    if not SUBSCRIPTION_ID.fullmatch(data["id"]) or not isinstance(
        data["enabled"], bool
    ):
        raise YubalError(UNEXPECTED_TEXT)
    presets = data.get("smart_playlists", [])
    if not isinstance(presets, list) or not all(isinstance(p, str) for p in presets):
        raise YubalError(UNEXPECTED_TEXT)
    return Subscription(
        data["id"],
        str(data["name"]),
        data["enabled"],
        data.get("last_synced_at"),
        tuple(presets),
    )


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
    changes = data.get("library_changes") or {}
    imported = data.get("library_import")
    library_import = None
    if isinstance(imported, dict) and isinstance(imported.get("status"), str):
        verified = imported.get("verified_tracks")
        url = imported.get("url")
        library_import = LibraryImport(
            imported["status"],
            int(verified) if verified is not None else None,
            url if isinstance(url, str) else None,
        )

    return Job(
        id=str(data["id"]),
        url=str(data["url"]),
        status=str(data["status"]),
        progress=float(data.get("progress") or 0),
        outcome=data.get("outcome"),
        playlist_preserved=data.get("playlist_preserved") is True,
        retryable_tracks=int(data.get("retryable_tracks") or 0),
        library_changes={
            key: int(changes[key])
            for key in ("audio", "playlists", "covers", "lyrics", "metadata")
            if changes.get(key)
        },
        library_import=library_import,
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


def _parse_error(status_code: int, data: Any, secrets: tuple[str, ...]) -> YubalError:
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

    if not isinstance(code, str):  # from something else than Yubal
        code = None
    if status_code == 401 and code in ACCESS_TEXTS:
        message = ACCESS_TEXTS[code]
    # A proxy or an upstream service can echo a URL or credentials. Check before
    # truncation to avoid returning even a prefix of a secret to Telegram.
    if (
        not isinstance(message, str)
        or not message
        or re.search(
            r"://|(?:authorization|x-api-key)\s*:|\bbearer\s+", message, re.IGNORECASE
        )
        or any(secret in message for secret in secrets)
    ):
        message = f"Yubal answered with the HTTP error {status_code}."

    return YubalError(message[:MAX_MESSAGE_LENGTH], code)
