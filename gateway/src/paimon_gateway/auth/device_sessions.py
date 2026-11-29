from __future__ import annotations

import hmac
import ipaddress
import secrets
import threading
import time
from collections import deque
from dataclasses import dataclass
from urllib.parse import urlparse


@dataclass(frozen=True, slots=True)
class Ticket:
    device_id: int
    expires_at: int


class TicketStore:
    def __init__(self, ttl_seconds: int = 30) -> None:
        self._ttl_seconds = ttl_seconds
        self._tickets: dict[str, Ticket] = {}
        self._lock = threading.Lock()

    def mint(self, device_id: int) -> tuple[str, int]:
        value = secrets.token_urlsafe(32)
        expires_at = int(time.time()) + self._ttl_seconds
        with self._lock:
            self._tickets[value] = Ticket(device_id=device_id, expires_at=expires_at)
            self._remove_expired_locked()
        return value, expires_at

    def consume(self, value: str) -> Ticket | None:
        now = int(time.time())
        with self._lock:
            ticket = self._tickets.pop(value, None)
            self._remove_expired_locked(now)
        if ticket is None or ticket.expires_at < now:
            return None
        return ticket

    def revoke_device(self, device_id: int) -> int:
        with self._lock:
            matching = [
                value
                for value, ticket in self._tickets.items()
                if ticket.device_id == device_id
            ]
            for value in matching:
                self._tickets.pop(value, None)
        return len(matching)

    def _remove_expired_locked(self, now: int | None = None) -> None:
        current = int(time.time()) if now is None else now
        expired = [key for key, ticket in self._tickets.items() if ticket.expires_at < current]
        for key in expired:
            self._tickets.pop(key, None)


@dataclass(slots=True)
class _PairingFailures:
    attempts: deque[float]
    cooldown_until: float = 0


class PairingAttemptLimiter:
    def __init__(
        self, *, max_failures: int, window_seconds: int, cooldown_seconds: int
    ) -> None:
        self._max_failures = max_failures
        self._window_seconds = window_seconds
        self._cooldown_seconds = cooldown_seconds
        self._clients: dict[str, _PairingFailures] = {}
        self._lock = threading.Lock()

    def retry_after(self, client_ip: str) -> int:
        now = time.monotonic()
        with self._lock:
            failures = self._clients.get(client_ip)
            if failures is None:
                return 0
            if failures.cooldown_until <= now:
                if failures.cooldown_until:
                    self._clients.pop(client_ip, None)
                return 0
            return max(1, int(failures.cooldown_until - now + 0.999))

    def record_failure(self, client_ip: str) -> None:
        now = time.monotonic()
        cutoff = now - self._window_seconds
        with self._lock:
            failures = self._clients.setdefault(client_ip, _PairingFailures(deque()))
            while failures.attempts and failures.attempts[0] < cutoff:
                failures.attempts.popleft()
            failures.attempts.append(now)
            if len(failures.attempts) >= self._max_failures:
                failures.cooldown_until = now + self._cooldown_seconds

    def reset(self, client_ip: str) -> None:
        with self._lock:
            self._clients.pop(client_ip, None)


def client_ip_from_request(
    peer_host: str, forwarded: str, x_forwarded_for: str, trusted_proxies: tuple[str, ...]
) -> str:
    if not _proxy_is_trusted(peer_host, trusted_proxies):
        return peer_host
    forwarded_ip = _first_forwarded_for(forwarded)
    if forwarded_ip:
        return forwarded_ip
    if x_forwarded_for:
        candidate = x_forwarded_for.split(",", 1)[0].strip()
        if candidate:
            return candidate
    return peer_host


def _proxy_is_trusted(peer_host: str, trusted_proxies: tuple[str, ...]) -> bool:
    for trusted in trusted_proxies:
        if hmac.compare_digest(peer_host, trusted):
            return True
        try:
            if ipaddress.ip_address(peer_host) in ipaddress.ip_network(trusted, strict=False):
                return True
        except ValueError:
            continue
    return False


def _first_forwarded_for(value: str) -> str:
    first_hop = value.split(",", 1)[0]
    for parameter in first_hop.split(";"):
        key, separator, raw_value = parameter.partition("=")
        if separator and key.strip().lower() == "for":
            candidate = raw_value.strip().strip('"')
            if candidate.startswith("[") and "]" in candidate:
                return candidate[1 : candidate.index("]")]
            if candidate.count(":") == 1:
                return candidate.split(":", 1)[0]
            return candidate
    return ""


def pairing_code_matches(expected: str, presented: str) -> bool:
    if not expected or not presented:
        return False
    return hmac.compare_digest(expected.encode("utf-8"), presented.encode("utf-8"))


def origin_is_allowed(origin: str | None, host: str, allowed_origins: tuple[str, ...]) -> bool:
    if not origin:
        return True
    normalized = origin.rstrip("/")
    if normalized in allowed_origins:
        return True
    try:
        return urlparse(normalized).netloc.lower() == host.lower()
    except ValueError:
        return False
