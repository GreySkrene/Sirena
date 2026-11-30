"""Small, dependency-free protection for the explicitly enabled LAN mode.

This module intentionally does not persist sessions or failed attempts.  A
server restart signs clients out and clears throttling state.
"""

from __future__ import annotations

import base64
import binascii
import hashlib
import hmac
import secrets
import time
from collections.abc import Callable
from dataclasses import dataclass


PIN_HASH_SCHEME = "pbkdf2_sha256"
PIN_HASH_ITERATIONS = 600_000
PIN_SALT_BYTES = 16
SESSION_COOKIE_NAME = "amadeus_lan_session"
MAX_TRACKED_CLIENTS = 10_000


def _b64encode(value: bytes) -> str:
    return base64.urlsafe_b64encode(value).decode("ascii").rstrip("=")


def _b64decode(value: str) -> bytes:
    return base64.urlsafe_b64decode(value + "=" * (-len(value) % 4))


def validate_pin(pin: str) -> None:
    """Reject weak/non-PIN input before deriving a verifier."""
    if not pin.isascii() or not pin.isdigit() or not 4 <= len(pin) <= 64:
        raise ValueError("PIN must contain 4 to 64 ASCII digits")


def hash_pin(pin: str, *, salt: bytes | None = None, iterations: int = PIN_HASH_ITERATIONS) -> str:
    validate_pin(pin)
    if iterations < 100_000:
        raise ValueError("PIN hash iterations must be at least 100000")
    active_salt = secrets.token_bytes(PIN_SALT_BYTES) if salt is None else salt
    if len(active_salt) < 16:
        raise ValueError("PIN hash salt must be at least 16 bytes")
    derived = hashlib.pbkdf2_hmac("sha256", pin.encode("ascii"), active_salt, iterations)
    return f"{PIN_HASH_SCHEME}${iterations}${_b64encode(active_salt)}${_b64encode(derived)}"


def verify_pin(pin: str, encoded_hash: str | None) -> bool:
    """Verify an encoded PBKDF2 verifier without exposing parse failures."""
    try:
        if not encoded_hash:
            return False
        scheme, raw_iterations, raw_salt, raw_derived = encoded_hash.split("$")
        iterations = int(raw_iterations)
        salt = _b64decode(raw_salt)
        expected = _b64decode(raw_derived)
        if scheme != PIN_HASH_SCHEME or iterations < 100_000 or len(salt) < 16 or len(expected) != 32:
            return False
        actual = hashlib.pbkdf2_hmac("sha256", pin.encode("utf-8"), salt, iterations)
        return hmac.compare_digest(actual, expected)
    except (AttributeError, UnicodeEncodeError, ValueError, binascii.Error):
        return False


def is_valid_pin_hash(encoded_hash: str | None) -> bool:
    """Validate storage format without needing or logging the PIN."""
    try:
        if not encoded_hash:
            return False
        scheme, raw_iterations, raw_salt, raw_derived = encoded_hash.split("$")
        return (
            scheme == PIN_HASH_SCHEME
            and int(raw_iterations) >= 100_000
            and len(_b64decode(raw_salt)) >= 16
            and len(_b64decode(raw_derived)) == 32
        )
    except (AttributeError, ValueError, binascii.Error):
        return False


@dataclass(frozen=True)
class LanSecuritySettings:
    enabled: bool
    pin_hash: str | None
    session_ttl_seconds: int
    login_max_attempts: int
    login_window_seconds: int
    login_lockout_seconds: int


@dataclass
class _FailureState:
    attempts: int
    first_attempt_at: float
    blocked_until: float = 0


class LanAuthenticator:
    """In-memory session and per-address login throttling state."""

    def __init__(self, configuration: LanSecuritySettings, *, clock: Callable[[], float] = time.monotonic):
        self.configuration = configuration
        self._clock = clock
        self._sessions: dict[str, float] = {}
        self._failures: dict[str, _FailureState] = {}

    def _prune(self, now: float) -> None:
        self._sessions = {token: expires_at for token, expires_at in self._sessions.items() if expires_at > now}
        self._failures = {
            address: state
            for address, state in self._failures.items()
            if state.blocked_until > now or state.first_attempt_at + self.configuration.login_window_seconds > now
        }
        # Retain the newest addresses if an attacker presents many unique IPs.
        if len(self._failures) > MAX_TRACKED_CLIENTS:
            oldest = sorted(self._failures, key=lambda address: self._failures[address].first_attempt_at)
            for address in oldest[:len(self._failures) - MAX_TRACKED_CLIENTS]:
                del self._failures[address]

    def is_authenticated(self, token: str | None) -> bool:
        now = self._clock()
        self._prune(now)
        return bool(token and self._sessions.get(token, 0) > now)

    def login(self, pin: str, client_address: str) -> tuple[bool, str | None, bool]:
        """Return ``(accepted, token, throttled)`` without retaining a PIN."""
        now = self._clock()
        self._prune(now)
        state = self._failures.get(client_address)
        if state and state.blocked_until > now:
            return False, None, True
        if verify_pin(pin, self.configuration.pin_hash):
            self._failures.pop(client_address, None)
            token = secrets.token_urlsafe(32)
            self._sessions[token] = now + self.configuration.session_ttl_seconds
            return True, token, False
        if state is None or state.first_attempt_at + self.configuration.login_window_seconds <= now:
            state = _FailureState(attempts=0, first_attempt_at=now)
            self._failures[client_address] = state
        state.attempts += 1
        if state.attempts >= self.configuration.login_max_attempts:
            state.blocked_until = now + self.configuration.login_lockout_seconds
            return False, None, True
        return False, None, False

    def logout(self, token: str | None) -> None:
        if token:
            self._sessions.pop(token, None)
