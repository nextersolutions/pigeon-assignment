"""Send events to the app over HTTP, retrying what is worth retrying."""

from __future__ import annotations

import time
from dataclasses import dataclass
from typing import Callable, Iterable

import httpx


class SendError(Exception):
    """An event could not be delivered (hard failure or retries exhausted)."""


class ConflictError(SendError):
    """409: the app saw a different event under the same key. Our data never does that."""


@dataclass
class SendStats:
    sent: int = 0
    accepted: int = 0
    duplicates: int = 0
    retries: int = 0


def wait_for_health(base_url: str, timeout_s: float = 60.0, *, client: httpx.Client | None = None,
                    sleep: Callable[[float], None] = time.sleep) -> None:
    """Poll GET /health until it answers 200 or ``timeout_s`` passes."""
    own = client is None
    client = client or httpx.Client(base_url=base_url, timeout=5.0)
    waited = 0.0
    try:
        while True:
            try:
                if client.get("/health").status_code == 200:
                    return
            except httpx.TransportError:
                pass
            if waited >= timeout_s:
                raise SendError(f"{base_url}/health not ready after {timeout_s:.0f}s")
            sleep(1.0)
            waited += 1.0
    finally:
        if own:
            client.close()


def send_events(base_url: str, events: Iterable[dict], *, client: httpx.Client | None = None,
                max_attempts: int = 8, backoff_s: float = 0.5, max_backoff_s: float = 10.0,
                sleep: Callable[[float], None] = time.sleep) -> SendStats:
    """POST each event in order. Retry connection errors, timeouts and 5xx with backoff.

    2xx = accepted (the body may say ``duplicate``); 409 and any other 4xx are hard errors.
    """
    own = client is None
    client = client or httpx.Client(base_url=base_url, timeout=10.0)
    stats = SendStats()
    try:
        for event in events:
            stats.sent += 1
            for attempt in range(1, max_attempts + 1):
                try:
                    resp = client.post("/events", json=event)
                except httpx.TransportError as exc:  # connect errors, timeouts, resets
                    problem = repr(exc)
                else:
                    if resp.status_code == 409:
                        raise ConflictError(f"409 for {event}: {resp.text}")
                    if 200 <= resp.status_code < 300:
                        stats.accepted += 1
                        if _status(resp) == "duplicate":
                            stats.duplicates += 1
                        break
                    if resp.status_code < 500:
                        raise SendError(f"{resp.status_code} for {event}: {resp.text}")
                    problem = f"HTTP {resp.status_code}"
                if attempt == max_attempts:
                    raise SendError(f"gave up after {attempt} attempts ({problem}) for {event}")
                stats.retries += 1
                sleep(min(max_backoff_s, backoff_s * 2 ** (attempt - 1)))
    finally:
        if own:
            client.close()
    return stats


def _status(resp: httpx.Response) -> str | None:
    try:
        return resp.json().get("status")
    except (ValueError, AttributeError):
        return None
