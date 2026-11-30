"""Private Telegram companion using outbound-only long polling.

The worker calls Telegram from the Windows server; Sirena exposes no webhook
or public listener. Pairing mutations stay separate from transport details so
offset persistence, replay protection, and the local allowlist remain testable.
"""

from __future__ import annotations

import hashlib
import json
import logging
import os
import re
import secrets
import threading
from dataclasses import dataclass
from datetime import datetime, time as clock_time, timedelta, timezone
from pathlib import Path
from tempfile import NamedTemporaryFile
from typing import Any, Callable, Protocol
from urllib.error import HTTPError, URLError
from urllib.request import Request, urlopen

from pydantic import SecretStr
from sqlalchemy import func, select, update
from sqlalchemy.orm import Session, sessionmaker

from .models import TelegramChatPairing, TelegramPairingCode, TelegramUpdateReceipt, TelegramWorkerState


PAIRING_CODE_TTL = timedelta(minutes=15)
POLL_TIMEOUT_SECONDS = 5
SEND_CARD_INTERVAL_SECONDS = 1.0
PAIRING_REQUEST_RECEIVED_MESSAGE = (
    "Pairing request received. Local approval in Sirena is still required before "
    "this chat can access anything. Once approved, Sirena can manually send your "
    "Daily 10; its cards provide buttons for star ratings, Types 0–5, "
    "Background-to-Stunner, Complete, and Add note. Once approved, send /help "
    "for Daily 10, title search, and rating-based song picks."
)

DAILY_SCHEDULER_POLL_SECONDS = 30.0
_LOGGER = logging.getLogger(__name__)


def _now_utc() -> datetime:
    return datetime.now(timezone.utc)


def _now_local() -> datetime:
    """Return an aware local time for the opt-in Daily 10 scheduler."""
    return datetime.now().astimezone()


def parse_daily_delivery_time(value: str) -> clock_time:
    """Parse the validated local ``HH:MM`` setting without accepting variants."""
    if not re.fullmatch(r"(?:[01]\d|2[0-3]):[0-5]\d", value):
        raise ValueError("daily delivery time must use 24-hour HH:MM")
    hour, minute = (int(part) for part in value.split(":", 1))
    return clock_time(hour=hour, minute=minute)


class TelegramDailyScheduler:
    """One local, opt-in Daily 10 attempt per calendar day.

    Telegram card receipts provide the durable idempotence boundary.  This
    in-memory guard only prevents a tight retry loop after a failed scheduled
    attempt; a restart safely retries any cards without a durable receipt.
    """

    def __init__(
        self,
        *,
        enabled: bool,
        delivery_time: str,
        worker_running: Callable[[], bool],
        deliver: Callable[[str], object],
        clock: Callable[[], datetime] = _now_local,
        sleeper: Callable[[float], None] | None = None,
        poll_seconds: float = DAILY_SCHEDULER_POLL_SECONDS,
    ):
        if poll_seconds <= 0:
            raise ValueError("daily scheduler poll_seconds must be positive")
        self._enabled = enabled
        self._delivery_time = parse_daily_delivery_time(delivery_time)
        self._worker_running = worker_running
        self._deliver = deliver
        self._clock = clock
        self._poll_seconds = poll_seconds
        self._stop = threading.Event()
        # The default wait is interruptible, which makes normal app shutdown
        # prompt. Tests may supply a no-op or controlled sleeper.
        self._sleeper = sleeper or self._stop.wait
        self._lock = threading.RLock()
        self._thread: threading.Thread | None = None
        self._attempted_date: str | None = None
        self._last_attempt_at: datetime | None = None
        self._last_success_at: datetime | None = None
        self._last_error_at: datetime | None = None
        self._last_error: str | None = None

    @property
    def is_running(self) -> bool:
        with self._lock:
            return bool(self._thread and self._thread.is_alive() and not self._stop.is_set())

    def status(self) -> dict[str, object]:
        with self._lock:
            return {
                "enabled": self._enabled,
                "local_time": self._delivery_time.strftime("%H:%M"),
                "state": "running" if self.is_running else ("disabled" if not self._enabled else "stopped"),
                "last_attempt_at": self._last_attempt_at.isoformat() if self._last_attempt_at else None,
                "last_success_at": self._last_success_at.isoformat() if self._last_success_at else None,
                "last_error_at": self._last_error_at.isoformat() if self._last_error_at else None,
                "last_error": self._last_error,
            }

    def start(self) -> bool:
        if not self._enabled:
            return False
        with self._lock:
            if self._thread and self._thread.is_alive():
                return False
            self._stop.clear()
            self._thread = threading.Thread(target=self._run, name="sirena-telegram-daily", daemon=True)
            self._thread.start()
            return True

    def stop(self, *, timeout_seconds: float = DAILY_SCHEDULER_POLL_SECONDS + 2) -> bool:
        with self._lock:
            thread = self._thread
            if thread is None or not thread.is_alive():
                return True
            self._stop.set()
        thread.join(timeout_seconds)
        return not thread.is_alive()

    def tick(self) -> bool:
        """Make the due daily attempt, returning whether this call attempted it."""
        if not self._enabled or not self._worker_running():
            return False
        now = self._clock()
        if now.tzinfo is None:
            raise ValueError("daily scheduler clock must return a timezone-aware local datetime")
        if now.time().replace(tzinfo=None) < self._delivery_time:
            return False
        local_date = now.date().isoformat()
        with self._lock:
            if self._attempted_date == local_date:
                return False
            self._attempted_date = local_date
            self._last_attempt_at = now
            self._last_error = None
        try:
            self._deliver(local_date)
        except Exception:
            # Delivery failures contain transport/configuration details. Do not
            # log or expose those potentially sensitive values from a daemon.
            with self._lock:
                self._last_error_at = now
                self._last_error = "Scheduled Daily 10 delivery failed; retry with /daily."
            _LOGGER.warning("Scheduled Telegram Daily 10 delivery failed.")
        else:
            with self._lock:
                self._last_success_at = now
        return True

    def _run(self) -> None:
        while not self._stop.is_set():
            self.tick()
            self._sleeper(self._poll_seconds)


def _as_utc(value: datetime) -> datetime:
    """SQLite returns naive datetimes even for timezone-aware columns."""
    return value.replace(tzinfo=timezone.utc) if value.tzinfo is None else value.astimezone(timezone.utc)


def _code_digest(code: str) -> str:
    return hashlib.sha256(code.encode("utf-8")).hexdigest()


def _safe_display_name(value: str | None) -> str | None:
    if value is None:
        return None
    normalized = " ".join(value.split())
    return normalized[:256] or None


class TelegramConfiguration:
    """A redacted in-memory token with an ignored local ``.env`` backing file."""

    def __init__(self, env_path: Path, token: SecretStr | None = None):
        self._env_path = env_path
        self._token = token.get_secret_value().strip() if token is not None else None

    @property
    def configured(self) -> bool:
        return bool(self._token)

    def bot_token(self) -> str:
        """Internal transport-only access; callers must never serialize it."""
        if not self._token:
            raise RuntimeError("Telegram is not configured")
        return self._token

    def bot_identity_fingerprint(self) -> str:
        """Return a non-reversible cache namespace for this configured bot."""
        return hashlib.sha256(self.bot_token().encode("utf-8")).hexdigest()

    def set_token(self, token: SecretStr) -> None:
        value = token.get_secret_value().strip()
        allowed_characters = set("abcdefghijklmnopqrstuvwxyzABCDEFGHIJKLMNOPQRSTUVWXYZ0123456789_-:")
        if not value or any(character not in allowed_characters for character in value) or len(value) > 512:
            raise ValueError("bot token must use only Telegram token characters and be no longer than 512 characters")
        self._write_env_value("SIRENA_TELEGRAM_BOT_TOKEN", value)
        self._token = value

    def _write_env_value(self, key: str, value: str) -> None:
        """Atomically replace only the named local configuration value.

        The caller has already rejected line breaks, so the token cannot alter
        adjacent dotenv settings.  The value is intentionally never logged.
        """
        self._env_path.parent.mkdir(parents=True, exist_ok=True)
        existing = self._env_path.read_text(encoding="utf-8") if self._env_path.exists() else ""
        prefix = f"{key}="
        lines = existing.splitlines()
        replaced = False
        updated: list[str] = []
        for line in lines:
            if line.startswith(prefix):
                if not replaced:
                    updated.append(f"{prefix}{value}")
                    replaced = True
                continue
            updated.append(line)
        if not replaced:
            updated.append(f"{prefix}{value}")
        content = "\n".join(updated).rstrip("\n") + "\n"
        with NamedTemporaryFile("w", encoding="utf-8", dir=self._env_path.parent, delete=False, newline="\n") as handle:
            handle.write(content)
            temporary_path = Path(handle.name)
        try:
            os.replace(temporary_path, self._env_path)
        finally:
            if temporary_path.exists():
                temporary_path.unlink()


class TelegramPairingService:
    """Create, approve, and revoke one-time-code pairing requests."""

    def __init__(self, configuration: TelegramConfiguration, *, clock: Callable[[], datetime] = _now_utc):
        self._configuration = configuration
        self._clock = clock

    def status(self, session: Session, *, worker: dict[str, object] | None = None) -> dict[str, object]:
        now = self._clock()
        active_code = session.scalar(
            select(TelegramPairingCode)
            .where(TelegramPairingCode.consumed_at.is_(None), TelegramPairingCode.expires_at > now)
            .order_by(TelegramPairingCode.created_at.desc())
        )
        pending = session.scalars(
            select(TelegramChatPairing)
            .where(TelegramChatPairing.status == "pending")
            .order_by(TelegramChatPairing.requested_at.asc())
        ).all()
        approved_count = session.scalar(
            select(func.count()).select_from(TelegramChatPairing).where(TelegramChatPairing.status == "approved")
        ) or 0
        last_update_id = session.scalar(select(func.max(TelegramUpdateReceipt.update_id)))
        return {
            "configured": self._configuration.configured,
            "worker": worker or {
                "state": "stopped" if self._configuration.configured else "not_configured",
                "long_polling_ready": self._configuration.configured,
                "last_update_id": last_update_id,
                "last_poll_at": None,
                "last_success_at": None,
                "last_error_at": None,
                "last_error": None,
                "last_delivery_at": None,
            },
            "pairing": {
                "active_code_expires_at": _as_utc(active_code.expires_at).isoformat() if active_code else None,
                "pending": [
                    {"id": item.id, "display_name": item.display_name, "requested_at": item.requested_at.isoformat()}
                    for item in pending
                ],
                "approved_count": approved_count,
            },
        }

    def create_pairing_code(self, session: Session) -> tuple[str, datetime]:
        if not self._configuration.configured:
            raise RuntimeError("Telegram is not configured")
        now = self._clock()
        # A new code supersedes every previously unconsumed code.  We do not
        # delete audit rows and never retain the plaintext replacement value.
        session.execute(
            update(TelegramPairingCode)
            .where(TelegramPairingCode.consumed_at.is_(None))
            .values(consumed_at=now)
        )
        code = secrets.token_urlsafe(18)
        expires_at = now + PAIRING_CODE_TTL
        session.add(TelegramPairingCode(code_digest=_code_digest(code), expires_at=expires_at))
        session.flush()
        return code, expires_at

    def record_start_update(
        self,
        session: Session,
        *,
        update_id: int,
        chat_id: str | int,
        user_id: str | int,
        start_parameter: str | None,
        display_name: str | None = None,
    ) -> str:
        """Apply one fetched ``/start`` update without sending a response.

        This is intentionally not an HTTP route. The outbound long-poll worker
        calls it after parsing Telegram's update envelope, commits the receipt,
        and only then advances its ``getUpdates`` offset.
        """
        if session.get(TelegramUpdateReceipt, update_id) is not None:
            return "duplicate"
        now = self._clock()
        chat_key, user_key = str(chat_id), str(user_id)
        disposition = "rejected"
        existing = session.scalar(select(TelegramChatPairing).where(TelegramChatPairing.chat_id == chat_key))
        if existing is not None and existing.user_id != user_key:
            disposition = "identity_mismatch"
        elif existing is not None and existing.status == "approved":
            disposition = "already_approved"
        elif existing is not None and existing.status == "pending":
            disposition = "already_pending"
        elif start_parameter and self._configuration.configured:
            pairing_code = session.scalar(
                select(TelegramPairingCode).where(TelegramPairingCode.code_digest == _code_digest(start_parameter))
            )
            if pairing_code is not None and pairing_code.consumed_at is None and _as_utc(pairing_code.expires_at) > now:
                pairing_code.consumed_at = now
                if existing is None:
                    session.add(TelegramChatPairing(
                        chat_id=chat_key,
                        user_id=user_key,
                        display_name=_safe_display_name(display_name),
                        status="pending",
                        source_update_id=update_id,
                    ))
                else:
                    existing.user_id = user_key
                    existing.display_name = _safe_display_name(display_name)
                    existing.status = "pending"
                    existing.requested_at = now
                    existing.approved_at = None
                    existing.revoked_at = None
                    existing.source_update_id = update_id
                disposition = "pending_approval"
            elif pairing_code is not None:
                disposition = "expired_or_used_code"
        session.add(TelegramUpdateReceipt(update_id=update_id, disposition=disposition))
        session.flush()
        return disposition

    def record_ignored_update(self, session: Session, *, update_id: int) -> str:
        """Persist a harmless update so a poll restart advances past it."""
        return self.record_update(session, update_id=update_id, disposition="ignored")

    def record_update(self, session: Session, *, update_id: int, disposition: str) -> str:
        """Persist an already-validated non-pairing update exactly once."""
        if session.get(TelegramUpdateReceipt, update_id) is not None:
            return "duplicate"
        session.add(TelegramUpdateReceipt(update_id=update_id, disposition=disposition[:32]))
        session.flush()
        return disposition

    def approve(self, session: Session, pairing_id: str) -> TelegramChatPairing | None:
        pairing = session.get(TelegramChatPairing, pairing_id)
        if pairing is None or pairing.status != "pending":
            return None
        pairing.status = "approved"
        pairing.approved_at = self._clock()
        pairing.revoked_at = None
        session.flush()
        return pairing

    def revoke(self, session: Session, pairing_id: str) -> TelegramChatPairing | None:
        pairing = session.get(TelegramChatPairing, pairing_id)
        if pairing is None or pairing.status == "revoked":
            return None
        pairing.status = "revoked"
        pairing.revoked_at = self._clock()
        session.flush()
        return pairing

    def is_allowed(self, session: Session, *, chat_id: str | int, user_id: str | int) -> bool:
        pairing = session.scalar(select(TelegramChatPairing).where(TelegramChatPairing.chat_id == str(chat_id)))
        return bool(pairing and pairing.status == "approved" and pairing.user_id == str(user_id))


class TelegramTransportError(RuntimeError):
    """A deliberately token-free Telegram transport failure."""


@dataclass(frozen=True)
class TelegramAudioDelivery:
    """The redacted, durable portion of a successful ``sendAudio`` result."""

    message_id: int | None
    file_id: str | None
    file_unique_id: str | None


class TelegramTransport(Protocol):
    def get_updates(self, *, offset: int | None, timeout_seconds: int) -> list[dict[str, Any]]: ...

    def send_message(self, *, chat_id: str, text: str, inline_keyboard: list[list[dict[str, str]]] | None = None) -> int | None: ...

    def send_audio(
        self,
        *,
        chat_id: str,
        audio: Path | str,
        caption: str,
        title: str,
        performer: str,
        filename: str,
        inline_keyboard: list[list[dict[str, str]]] | None = None,
    ) -> TelegramAudioDelivery: ...

    def answer_callback_query(self, *, callback_query_id: str, text: str | None = None) -> None: ...

    def edit_message(self, *, chat_id: str, message_id: int, text: str, inline_keyboard: list[list[dict[str, str]]] | None = None) -> None: ...

    def edit_message_caption(self, *, chat_id: str, message_id: int, caption: str, inline_keyboard: list[list[dict[str, str]]] | None = None) -> None: ...


class TelegramBotApiTransport:
    """Small standard-library Telegram Bot API client with no webhook support."""

    def __init__(self, configuration: TelegramConfiguration):
        self._configuration = configuration

    def _call(self, method: str, payload: dict[str, Any], *, timeout_seconds: int) -> Any:
        token = self._configuration.bot_token()
        body = json.dumps(payload).encode("utf-8")
        request = Request(
            f"https://api.telegram.org/bot{token}/{method}",
            data=body,
            headers={"Content-Type": "application/json"},
            method="POST",
        )
        try:
            with urlopen(request, timeout=timeout_seconds + 5) as response:
                document = json.loads(response.read().decode("utf-8"))
        except (HTTPError, URLError, OSError, ValueError) as error:
            # Never propagate URL text: it includes the BotFather token.
            raise TelegramTransportError("Telegram service request failed") from error
        if not isinstance(document, dict) or document.get("ok") is not True:
            raise TelegramTransportError("Telegram service rejected the request")
        return document.get("result")

    def _call_multipart_audio(
        self,
        *,
        chat_id: str,
        audio_path: Path,
        caption: str,
        title: str,
        performer: str,
        filename: str,
        inline_keyboard: list[list[dict[str, str]]] | None,
    ) -> Any:
        """Upload a derived MP3 without ever exposing its local path."""
        try:
            audio_bytes = audio_path.read_bytes()
        except OSError as error:
            raise TelegramTransportError("Telegram audio attachment could not be read") from error
        # The preparation layer enforces this limit before this point.  Keep a
        # transport-side guard so an accidental caller cannot buffer an unsafe
        # attachment in memory or send one to Telegram.
        if not 0 < len(audio_bytes) <= 50_000_000:
            raise TelegramTransportError("Telegram audio attachment exceeds the supported size")
        boundary = f"----sirena-{secrets.token_hex(16)}"
        fields: list[tuple[str, str]] = [
            ("chat_id", chat_id), ("caption", caption), ("title", title), ("performer", performer),
        ]
        if inline_keyboard:
            fields.append(("reply_markup", json.dumps({"inline_keyboard": inline_keyboard}, separators=(",", ":"))))
        body = bytearray()
        for name, value in fields:
            body.extend(f"--{boundary}\r\n".encode("ascii"))
            body.extend(f'Content-Disposition: form-data; name="{name}"\r\n\r\n'.encode("ascii"))
            body.extend(value.encode("utf-8"))
            body.extend(b"\r\n")
        # The caller provides a sanitized display filename derived from the
        # catalog title. It is never a source filename or local path.
        body.extend(f"--{boundary}\r\n".encode("ascii"))
        body.extend(f'Content-Disposition: form-data; name="audio"; filename="{filename}"\r\n'.encode("ascii"))
        body.extend(b"Content-Type: audio/mpeg\r\n\r\n")
        body.extend(audio_bytes)
        body.extend(b"\r\n")
        body.extend(f"--{boundary}--\r\n".encode("ascii"))
        token = self._configuration.bot_token()
        request = Request(
            f"https://api.telegram.org/bot{token}/sendAudio",
            data=bytes(body),
            headers={"Content-Type": f"multipart/form-data; boundary={boundary}"},
            method="POST",
        )
        try:
            # A 50 MB upload can reasonably take minutes on an asymmetric home
            # connection. Scale the request budget from a conservative 256
            # KiB/s floor (about 72 seconds for 11 MB), with a firm cap so the
            # worker remains recoverable.
            upload_timeout = min(180, max(30, 30 + (len(audio_bytes) + 262_143) // 262_144))
            with urlopen(request, timeout=upload_timeout) as response:
                document = json.loads(response.read().decode("utf-8"))
        except (HTTPError, URLError, OSError, ValueError) as error:
            # The request URL includes the BotFather token, and must never
            # reach an operator response, state record, or log message.
            raise TelegramTransportError("Telegram service request failed") from error
        if not isinstance(document, dict) or document.get("ok") is not True:
            raise TelegramTransportError("Telegram service rejected the request")
        return document.get("result")

    def get_updates(self, *, offset: int | None, timeout_seconds: int) -> list[dict[str, Any]]:
        result = self._call(
            "getUpdates",
            {"offset": offset, "timeout": timeout_seconds, "allowed_updates": ["message", "callback_query"]},
            timeout_seconds=timeout_seconds,
        )
        if not isinstance(result, list) or not all(isinstance(item, dict) for item in result):
            raise TelegramTransportError("Telegram returned an invalid update payload")
        return result

    def send_message(self, *, chat_id: str, text: str, inline_keyboard: list[list[dict[str, str]]] | None = None) -> int | None:
        payload: dict[str, Any] = {"chat_id": chat_id, "text": text, "disable_web_page_preview": True}
        if inline_keyboard:
            payload["reply_markup"] = {"inline_keyboard": inline_keyboard}
        result = self._call("sendMessage", payload, timeout_seconds=15)
        return result.get("message_id") if isinstance(result, dict) and isinstance(result.get("message_id"), int) else None

    @staticmethod
    def _audio_delivery(result: Any) -> TelegramAudioDelivery:
        if not isinstance(result, dict):
            return TelegramAudioDelivery(None, None, None)
        audio = result.get("audio")
        return TelegramAudioDelivery(
            result.get("message_id") if isinstance(result.get("message_id"), int) else None,
            audio.get("file_id") if isinstance(audio, dict) and isinstance(audio.get("file_id"), str) else None,
            audio.get("file_unique_id") if isinstance(audio, dict) and isinstance(audio.get("file_unique_id"), str) else None,
        )

    def send_audio(
        self,
        *,
        chat_id: str,
        audio: Path | str,
        caption: str,
        title: str,
        performer: str,
        filename: str,
        inline_keyboard: list[list[dict[str, str]]] | None = None,
    ) -> TelegramAudioDelivery:
        if isinstance(audio, Path):
            return self._audio_delivery(self._call_multipart_audio(
                chat_id=chat_id, audio_path=audio, caption=caption, title=title, performer=performer,
                filename=filename, inline_keyboard=inline_keyboard,
            ))
        payload: dict[str, Any] = {
            "chat_id": chat_id, "audio": audio, "caption": caption,
            "title": title, "performer": performer,
        }
        if inline_keyboard:
            payload["reply_markup"] = {"inline_keyboard": inline_keyboard}
        return self._audio_delivery(self._call("sendAudio", payload, timeout_seconds=20))

    def answer_callback_query(self, *, callback_query_id: str, text: str | None = None) -> None:
        payload: dict[str, Any] = {"callback_query_id": callback_query_id}
        if text:
            payload["text"] = text[:200]
        self._call("answerCallbackQuery", payload, timeout_seconds=10)

    def edit_message(self, *, chat_id: str, message_id: int, text: str, inline_keyboard: list[list[dict[str, str]]] | None = None) -> None:
        payload: dict[str, Any] = {"chat_id": chat_id, "message_id": message_id, "text": text, "disable_web_page_preview": True}
        if inline_keyboard:
            payload["reply_markup"] = {"inline_keyboard": inline_keyboard}
        self._call("editMessageText", payload, timeout_seconds=10)

    def edit_message_caption(self, *, chat_id: str, message_id: int, caption: str, inline_keyboard: list[list[dict[str, str]]] | None = None) -> None:
        payload: dict[str, Any] = {"chat_id": chat_id, "message_id": message_id, "caption": caption}
        if inline_keyboard:
            payload["reply_markup"] = {"inline_keyboard": inline_keyboard}
        self._call("editMessageCaption", payload, timeout_seconds=10)


class TelegramLongPollWorker:
    """Stoppable outbound-only polling worker; no listener or webhook exists."""

    def __init__(
        self,
        configuration: TelegramConfiguration,
        pairing: TelegramPairingService,
        session_factory: sessionmaker[Session],
        transport_factory: Callable[[TelegramConfiguration], TelegramTransport] = TelegramBotApiTransport,
        *,
        clock: Callable[[], datetime] = _now_utc,
        sleeper: Callable[[float], None] | None = None,
        callback_handler: Callable[[Session, dict[str, Any]], dict[str, Any]] | None = None,
        message_handler: Callable[[Session, dict[str, Any]], str | dict[str, Any]] | None = None,
    ):
        self._configuration = configuration
        self._pairing = pairing
        self._session_factory = session_factory
        self._transport_factory = transport_factory
        self._clock = clock
        self._sleeper = sleeper or (lambda seconds: threading.Event().wait(seconds))
        self._callback_handler = callback_handler
        self._message_handler = message_handler
        self._stop = threading.Event()
        self._lock = threading.Lock()
        self._thread: threading.Thread | None = None
        self._transport: TelegramTransport | None = None

    def _state(self, session: Session) -> TelegramWorkerState:
        state = session.get(TelegramWorkerState, 1)
        if state is None:
            state = TelegramWorkerState(id=1, state="stopped")
            session.add(state)
            session.flush()
        return state

    def _mutate_state(self, **values: object) -> None:
        with self._session_factory() as session:
            state = self._state(session)
            for name, value in values.items():
                setattr(state, name, value)
            session.commit()

    def status(self, session: Session) -> dict[str, object]:
        state = session.get(TelegramWorkerState, 1)
        last_update_id = session.scalar(select(func.max(TelegramUpdateReceipt.update_id)))
        configured = self._configuration.configured
        current_state = "not_configured" if not configured else (state.state if state else "stopped")
        return {
            "state": current_state,
            # A configured token is not a connected companion.  Readiness
            # means the local worker thread is actually alive.
            "long_polling_ready": configured and self.is_running,
            "last_update_id": last_update_id,
            "last_poll_at": state.last_poll_at.isoformat() if state and state.last_poll_at else None,
            "last_success_at": state.last_success_at.isoformat() if state and state.last_success_at else None,
            "last_error_at": state.last_error_at.isoformat() if state and state.last_error_at else None,
            "last_error": state.last_error if state else None,
            "last_delivery_at": state.last_delivery_at.isoformat() if state and state.last_delivery_at else None,
        }

    @property
    def is_running(self) -> bool:
        with self._lock:
            return bool(self._thread and self._thread.is_alive() and not self._stop.is_set())

    def is_ready_for_pairing(self) -> bool:
        if not self.is_running:
            return False
        with self._session_factory() as session:
            state = session.get(TelegramWorkerState, 1)
            return bool(state and state.state == "running")

    def start(self) -> bool:
        if not self._configuration.configured:
            raise RuntimeError("Telegram is not configured")
        with self._lock:
            if self._thread and self._thread.is_alive():
                return False
            self._stop.clear()
            self._transport = self._transport_factory(self._configuration)
            self._mutate_state(state="starting", last_error=None)
            self._thread = threading.Thread(target=self._run, name="sirena-telegram-poll", daemon=True)
            self._thread.start()
            return True

    def stop(self, *, timeout_seconds: float = POLL_TIMEOUT_SECONDS + 6) -> bool:
        with self._lock:
            thread = self._thread
            if thread is None or not thread.is_alive():
                self._mutate_state(state="stopped")
                return True
            self._stop.set()
            self._mutate_state(state="stopping")
        thread.join(timeout_seconds)
        return not thread.is_alive()

    def _run(self) -> None:
        try:
            while not self._stop.is_set():
                try:
                    self.poll_once()
                except Exception as error:  # transport errors must not kill the worker
                    try:
                        self._record_error(error)
                    except Exception:
                        # State reporting is diagnostic, not a reason to stop
                        # consuming Telegram updates. In particular, a busy
                        # SQLite writer can make both the poll-state write and
                        # this follow-up write fail during the same interval.
                        _LOGGER.warning("Telegram worker could not persist its redacted error state; retrying.")
                    self._stop.wait(1)
        finally:
            if self._stop.is_set():
                try:
                    self._mutate_state(state="stopped")
                except Exception:
                    _LOGGER.warning("Telegram worker stopped but could not persist its stopped state.")

    def _record_error(self, _error: Exception) -> None:
        # The actual exception can contain network details and, for a malformed
        # client, a URL.  Persist a stable, redacted operator-safe summary.
        self._mutate_state(
            state="error",
            last_error="Telegram service request failed; retrying locally.",
            last_error_at=self._clock(),
        )

    def _next_offset(self, session: Session) -> int | None:
        latest = session.scalar(select(func.max(TelegramUpdateReceipt.update_id)))
        return latest + 1 if latest is not None else None

    def _parse_start(self, text: object) -> str | None:
        if not isinstance(text, str):
            return None
        match = re.fullmatch(r"/start(?:@[A-Za-z0-9_]+)?(?:\s+([^\s]+))?\s*", text)
        return match.group(1) if match else None

    def _apply_update(self, update: dict[str, Any]) -> None:
        update_id = update.get("update_id")
        if not isinstance(update_id, int) or update_id < 0:
            raise TelegramTransportError("Telegram returned an invalid update payload")
        callback = update.get("callback_query")
        if isinstance(callback, dict):
            self._apply_callback(update_id, callback)
            return
        message = update.get("message")
        pairing_request_received = False
        pairing_chat_id: str | None = None
        reply_text: str | None = None
        reply_chat_id: str | None = None
        with self._session_factory() as session:
            if session.get(TelegramUpdateReceipt, update_id) is not None:
                return
            if not isinstance(message, dict):
                self._pairing.record_ignored_update(session, update_id=update_id)
                session.commit()
                return
            chat, sender = message.get("chat"), message.get("from")
            if (
                not isinstance(chat, dict)
                or chat.get("type") != "private"
                or not isinstance(sender, dict)
                or not isinstance(chat.get("id"), int)
                or not isinstance(sender.get("id"), int)
            ):
                self._pairing.record_ignored_update(session, update_id=update_id)
                session.commit()
                return
            display_name = " ".join(part for part in (sender.get("first_name"), sender.get("last_name")) if isinstance(part, str)) or sender.get("username")
            start_parameter = self._parse_start(message.get("text"))
            if start_parameter is not None or (isinstance(message.get("text"), str) and message["text"].lstrip().startswith("/start")):
                disposition = self._pairing.record_start_update(
                    session,
                    update_id=update_id,
                    chat_id=chat["id"],
                    user_id=sender["id"],
                    start_parameter=start_parameter,
                    display_name=display_name if isinstance(display_name, str) else None,
                )
                pairing_request_received = disposition == "pending_approval"
                pairing_chat_id = str(chat["id"])
            elif self._message_handler is not None:
                outcome = self._message_handler(session, {"chat_id": chat["id"], "user_id": sender["id"], "message": message})
                if isinstance(outcome, dict):
                    disposition = str(outcome.get("disposition", "ignored"))
                    candidate_reply = outcome.get("reply")
                    if isinstance(candidate_reply, str) and candidate_reply.strip():
                        reply_text = candidate_reply
                        reply_chat_id = str(chat["id"])
                else:
                    disposition = outcome
                self._pairing.record_update(session, update_id=update_id, disposition=disposition)
            else:
                self._pairing.record_ignored_update(session, update_id=update_id)
            # Only a successfully recorded valid pairing request receives this
            # acknowledgement. Other unpaired traffic remains silent.
            session.commit()
        if pairing_request_received and pairing_chat_id is not None:
            transport = self._transport
            if transport is not None:
                transport.send_message(chat_id=pairing_chat_id, text=PAIRING_REQUEST_RECEIVED_MESSAGE)
        # Send command replies only after their receipt and catalog work commit,
        # so a poll retry cannot acknowledge a rolled-back local action.
        if reply_text is not None and reply_chat_id is not None:
            transport = self._transport
            if transport is not None:
                transport.send_message(chat_id=reply_chat_id, text=reply_text)

    def _apply_callback(self, update_id: int, callback: dict[str, Any]) -> None:
        callback_id = callback.get("id")
        sender, message, data = callback.get("from"), callback.get("message"), callback.get("data")
        if not isinstance(callback_id, str) or not isinstance(sender, dict) or not isinstance(message, dict) or not isinstance(data, str):
            with self._session_factory() as session:
                self._pairing.record_ignored_update(session, update_id=update_id)
                session.commit()
            return
        chat = message.get("chat")
        if (
            not isinstance(chat, dict)
            or chat.get("type") != "private"
            or not isinstance(chat.get("id"), int)
            or not isinstance(sender.get("id"), int)
        ):
            with self._session_factory() as session:
                self._pairing.record_ignored_update(session, update_id=update_id)
                session.commit()
            return
        outcome: dict[str, Any] = {"disposition": "ignored", "answer": None}
        with self._session_factory() as session:
            if session.get(TelegramUpdateReceipt, update_id) is not None:
                outcome = {"disposition": "duplicate", "answer": "Already received"}
            elif self._callback_handler is not None:
                outcome = self._callback_handler(session, {
                    "callback_id": callback_id,
                    "data": data,
                    "chat_id": chat["id"],
                    "user_id": sender["id"],
                    "message_id": message.get("message_id"),
                })
                self._pairing.record_update(session, update_id=update_id, disposition=str(outcome.get("disposition", "ignored")))
                session.commit()
            else:
                self._pairing.record_ignored_update(session, update_id=update_id)
                session.commit()
        transport = self._transport
        if transport is None:
            return
        try:
            transport.answer_callback_query(callback_query_id=callback_id, text=outcome.get("answer"))
            if outcome.get("edit_caption") and isinstance(message.get("message_id"), int):
                transport.edit_message_caption(
                    chat_id=str(chat["id"]),
                    message_id=message["message_id"],
                    caption=str(outcome["edit_caption"]),
                    inline_keyboard=outcome.get("inline_keyboard"),
                )
            elif outcome.get("edit") and isinstance(message.get("message_id"), int):
                transport.edit_message(
                    chat_id=str(chat["id"]),
                    message_id=message["message_id"],
                    text=str(outcome["edit"]),
                    inline_keyboard=outcome.get("inline_keyboard"),
                )
        except Exception as error:
            self._record_error(error)

    def poll_once(self) -> int:
        transport = self._transport
        if transport is None:
            raise RuntimeError("Telegram worker has not been started")
        with self._session_factory() as session:
            offset = self._next_offset(session)
        self._mutate_state(last_poll_at=self._clock())
        updates = transport.get_updates(offset=offset, timeout_seconds=POLL_TIMEOUT_SECONDS)
        for update in updates:
            self._apply_update(update)
        self._mutate_state(state="running", last_success_at=self._clock(), last_error=None)
        return len(updates)

    def send_daily_cards(self, *, chat_ids: list[str], cards: list[str]) -> int:
        transport = self._transport
        if transport is None:
            raise RuntimeError("Telegram worker has not been started")
        sent = 0
        try:
            for chat_id in chat_ids:
                for index, card in enumerate(cards):
                    transport.send_message(chat_id=chat_id, text=card)
                    sent += 1
                    if index < len(cards) - 1:
                        self._sleeper(SEND_CARD_INTERVAL_SECONDS)
        except Exception as error:
            self._record_error(error)
            raise TelegramTransportError("Telegram Daily 10 delivery failed") from error
        self._mutate_state(last_delivery_at=self._clock(), last_error=None)
        return sent

    def send_interactive_cards(
        self,
        cards: list[dict[str, Any]],
        *,
        before_send: Callable[[dict[str, Any]], bool] | None = None,
        on_sent: Callable[[str, int | None, TelegramAudioDelivery | None], None] | None = None,
        operator_warning: str | None = None,
    ) -> list[tuple[str, int | None]]:
        """Send prepared cards and return their durable IDs with Telegram IDs."""
        transport = self._transport
        if transport is None:
            raise RuntimeError("Telegram worker has not been started")
        sent: list[tuple[str, int | None]] = []
        try:
            for index, card in enumerate(cards):
                # Approval can be revoked while a paced delivery is in flight.
                # Check immediately before every outbound catalog card.
                if before_send is not None and not before_send(card):
                    continue
                delivery: TelegramAudioDelivery | None = None
                audio = card.get("audio")
                if isinstance(audio, (Path, str)):
                    try:
                        delivery = transport.send_audio(
                            chat_id=str(card["chat_id"]),
                            audio=audio,
                            caption=str(card["text"]),
                            title=str(card["audio_title"]),
                            performer=str(card["audio_performer"]),
                            filename=str(card["audio_filename"]),
                            inline_keyboard=card.get("inline_keyboard"),
                        )
                    except TelegramTransportError:
                        # Telegram file IDs belong to one bot and can be
                        # invalidated. A rejected cached ID has not delivered
                        # a message, so retry once from the derived cache.
                        replacement = card.get("audio_upload_path")
                        if not isinstance(audio, str) or not isinstance(replacement, Path):
                            raise
                        card["audio_reuploaded"] = True
                        delivery = transport.send_audio(
                            chat_id=str(card["chat_id"]),
                            audio=replacement,
                            caption=str(card["text"]),
                            title=str(card["audio_title"]),
                            performer=str(card["audio_performer"]),
                            filename=str(card["audio_filename"]),
                            inline_keyboard=card.get("inline_keyboard"),
                        )
                    message_id = delivery.message_id
                else:
                    message_id = transport.send_message(
                        chat_id=str(card["chat_id"]),
                        text=str(card["text"]),
                        inline_keyboard=card.get("inline_keyboard"),
                    )
                sent.append((str(card["card_id"]), message_id))
                # Persist each successful card before attempting the next one.
                # A subsequent retry can therefore skip it after a partial error.
                if on_sent is not None:
                    on_sent(str(card["card_id"]), message_id, delivery)
                if index < len(cards) - 1:
                    self._sleeper(SEND_CARD_INTERVAL_SECONDS)
        except Exception as error:
            self._record_error(error)
            raise TelegramTransportError("Telegram Daily 10 delivery failed") from error
        self._mutate_state(last_delivery_at=self._clock(), last_error=operator_warning)
        return sent
