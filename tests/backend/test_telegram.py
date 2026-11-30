from __future__ import annotations

from datetime import datetime, timedelta, timezone
from pathlib import Path
import sqlite3
import threading
import time
from unittest.mock import patch

from fastapi.testclient import TestClient
from pydantic import SecretStr
from sqlalchemy import func, select
from sqlalchemy.orm import Session

from app.config import Settings
from app.database import build_engine, upgrade_database
from app.main import create_app
from app.models import AnnotationEvent, Collection, Generation, GenerationType, TelegramAudioUpload, TelegramCallbackAction, TelegramChatPairing, TelegramDailyCard, TelegramPairingCode, TelegramUpdateReceipt
from app.telegram import TelegramAudioDelivery, TelegramBotApiTransport, TelegramConfiguration, TelegramDailyScheduler, TelegramLongPollWorker, TelegramPairingService, TelegramTransportError
from app.telegram_audio import TelegramAudioPreparer
from .helpers import write_wav


TEST_BOT_TOKEN = "123456789:telegram-test-token-never-store-this-in-the-catalog"


def _database_url(path: Path) -> str:
    return f"sqlite:///{path.as_posix()}"


def _service(config_path: Path, now: list[datetime]) -> TelegramPairingService:
    configuration = TelegramConfiguration(config_path, SecretStr(TEST_BOT_TOKEN))
    return TelegramPairingService(configuration, clock=lambda: now[0])


class FakeTelegramTransport:
    """In-memory transport keeps worker tests fully offline and stoppable."""

    def __init__(self) -> None:
        self.stop_wait = threading.Event()
        self.polls: list[int | None] = []
        self.sent: list[tuple[str, str]] = []
        self.audio_sent: list[tuple[str, Path | str, str]] = []
        self.audio_metadata: list[tuple[str, str, str]] = []
        self.keyboards: list[list[list[dict[str, str]]] | None] = []
        self.callback_answers: list[tuple[str, str | None]] = []
        self.edits: list[tuple[str, int, str]] = []
        self.caption_edits: list[tuple[str, int, str]] = []
        self.send_attempts = 0
        self.fail_after: int | None = None
        self.reject_cached_audio_once = False
        self.on_send = None
        self._updates: list[list[dict]] = []
        self._lock = threading.Lock()

    def queue_updates(self, *updates: dict) -> None:
        with self._lock:
            self._updates.append(list(updates))

    def get_updates(self, *, offset: int | None, timeout_seconds: int) -> list[dict]:
        self.polls.append(offset)
        with self._lock:
            if self._updates:
                return self._updates.pop(0)
        self.stop_wait.wait(0.01)
        return []

    def send_message(self, *, chat_id: str, text: str, inline_keyboard=None) -> int:
        self.send_attempts += 1
        if self.fail_after is not None and self.send_attempts > self.fail_after:
            raise RuntimeError("simulated transport failure")
        self.sent.append((chat_id, text))
        self.keyboards.append(inline_keyboard)
        if self.on_send is not None:
            self.on_send(chat_id)
        return len(self.sent)

    def send_audio(self, *, chat_id: str, audio: Path | str, caption: str, title: str, performer: str, filename: str, inline_keyboard=None) -> TelegramAudioDelivery:
        if isinstance(audio, str) and self.reject_cached_audio_once:
            self.reject_cached_audio_once = False
            raise TelegramTransportError("simulated stale cached file id")
        self.send_attempts += 1
        if self.fail_after is not None and self.send_attempts > self.fail_after:
            raise RuntimeError("simulated transport failure")
        self.audio_sent.append((chat_id, audio, caption))
        self.audio_metadata.append((title, performer, filename))
        self.sent.append((chat_id, caption))
        self.keyboards.append(inline_keyboard)
        if self.on_send is not None:
            self.on_send(chat_id)
        serial = len(self.audio_sent)
        return TelegramAudioDelivery(len(self.sent), f"telegram-file-{serial}", f"telegram-unique-{serial}")

    def answer_callback_query(self, *, callback_query_id: str, text: str | None = None) -> None:
        self.callback_answers.append((callback_query_id, text))

    def edit_message(self, *, chat_id: str, message_id: int, text: str, inline_keyboard=None) -> None:
        self.edits.append((chat_id, message_id, text))

    def edit_message_caption(self, *, chat_id: str, message_id: int, caption: str, inline_keyboard=None) -> None:
        self.caption_edits.append((chat_id, message_id, caption))


def _fake_transport_factory(fake: FakeTelegramTransport):
    return lambda _configuration: fake


def _eventually(assertion, *, timeout_seconds: float = 2) -> None:
    deadline = time.monotonic() + timeout_seconds
    while True:
        try:
            assertion()
            return
        except AssertionError:
            if time.monotonic() >= deadline:
                raise
            time.sleep(0.01)


def test_daily_scheduler_catches_up_once_after_its_local_time_and_stops_cleanly() -> None:
    now = [datetime(2026, 11, 17, 8, 59, tzinfo=timezone.utc)]
    worker_running = [False]
    delivered: list[str] = []
    scheduler = TelegramDailyScheduler(
        enabled=True,
        delivery_time="09:00",
        worker_running=lambda: worker_running[0],
        deliver=delivered.append,
        clock=lambda: now[0],
    )

    # It does not manufacture a delivery before the time or while the local
    # worker is stopped. Once the worker is available after the configured
    # time, the first tick is the startup catch-up attempt.
    assert not scheduler.tick()
    now[0] = datetime(2026, 11, 17, 9, 5, tzinfo=timezone.utc)
    assert not scheduler.tick()
    worker_running[0] = True
    assert scheduler.tick()
    assert delivered == ["2026-11-17"]
    assert not scheduler.tick()
    assert scheduler.status()["last_success_at"] == now[0].isoformat()

    # A next-day startup/tick is a new attempt; durable card receipts inside
    # the delivery path prevent retransmitting cards that already succeeded.
    now[0] = datetime(2026, 11, 18, 9, 5, tzinfo=timezone.utc)
    assert scheduler.tick()
    assert delivered == ["2026-11-17", "2026-11-18"]
    assert scheduler.start()
    assert scheduler.stop()


def test_daily_scheduler_redacts_failures_and_does_not_spin_retry() -> None:
    now = [datetime(2026, 11, 17, 9, 5, tzinfo=timezone.utc)]
    attempts = [0]

    def fail(_date: str) -> None:
        attempts[0] += 1
        raise RuntimeError("do not expose transport details")

    scheduler = TelegramDailyScheduler(
        enabled=True,
        delivery_time="09:00",
        worker_running=lambda: True,
        deliver=fail,
        clock=lambda: now[0],
    )
    assert scheduler.tick()
    assert not scheduler.tick()
    assert attempts == [1]
    status = scheduler.status()
    assert status["last_error"] == "Scheduled Daily 10 delivery failed; retry with /daily."
    assert "transport" not in str(status)


def test_opt_in_daily_scheduler_delivers_after_server_startup(tmp_path: Path) -> None:
    """The app wires the scheduler to the durable card-delivery path."""
    catalog_path = tmp_path / "catalog.sqlite3"
    config_path = tmp_path / "local.env"
    media_root = tmp_path / "media"
    for index in range(10):
        write_wav(media_root / "Daily" / f"song-{index}.wav", comment=f"Suno id 00000000-0000-4000-8000-{index:012d}")

    # Prepare catalog and a pairing before the scheduled server process starts.
    preparation = create_app(_database_url(catalog_path), app_settings=Settings(_env_file=None), telegram_config_path=config_path)
    with TestClient(preparation) as client:
        root = client.post("/api/library-roots", json={"display_name": "test", "path": str(media_root)}).json()
        assert client.post("/api/scans", json={"library_root_id": root["id"], "mode": "sample", "sample_limit": 25}).status_code == 201
    service = _service(config_path, [datetime(2026, 11, 17, tzinfo=timezone.utc)])
    engine = build_engine(_database_url(catalog_path))
    try:
        with Session(engine) as session:
            code, _ = service.create_pairing_code(session)
            service.record_start_update(session, update_id=990, chat_id=990, user_id=991, start_parameter=code)
            pairing = session.scalar(select(TelegramChatPairing).where(TelegramChatPairing.chat_id == "990"))
            assert pairing is not None
            assert service.approve(session, pairing.id) is not None
            session.commit()
    finally:
        engine.dispose()

    fake = FakeTelegramTransport()
    scheduled = create_app(
        _database_url(catalog_path),
        app_settings=Settings(
            _env_file=None,
            telegram_bot_token=SecretStr(TEST_BOT_TOKEN),
            telegram_daily_send_enabled=True,
            telegram_daily_send_time="09:00",
        ),
        telegram_config_path=config_path,
        telegram_transport_factory=_fake_transport_factory(fake),
        telegram_sleeper=lambda _seconds: None,
        telegram_daily_clock=lambda: datetime(2026, 11, 17, 9, 5, tzinfo=timezone.utc),
    )
    with TestClient(scheduled) as client:
        _eventually(lambda: assert_daily_cards_sent(fake, 10))
        # Sending the tenth card becomes observable just before the scheduler
        # records the successful completed delivery. Wait for that second,
        # authoritative state transition instead of racing its daemon thread.
        def scheduler_recorded_success() -> None:
            status = client.get("/api/telegram/status").json()["daily_schedule"]
            assert status["last_success_at"] is not None

        _eventually(scheduler_recorded_success)
        status = client.get("/api/telegram/status").json()["daily_schedule"]
        assert status["enabled"] is True
        assert status["local_time"] == "09:00"
        assert status["last_success_at"] is not None


def assert_daily_cards_sent(transport: FakeTelegramTransport, expected: int) -> None:
    assert len(transport.sent) == expected


def test_telegram_token_is_redacted_and_never_written_to_catalog(tmp_path: Path) -> None:
    catalog_path = tmp_path / "catalog.sqlite3"
    config_path = tmp_path / "local.env"
    application = create_app(
        _database_url(catalog_path),
        app_settings=Settings(_env_file=None),
        telegram_config_path=config_path,
    )
    with TestClient(application) as client:
        saved = client.put("/api/telegram/config", json={"bot_token": TEST_BOT_TOKEN})
        assert saved.status_code == 200
        assert saved.json() == {"configured": True}
        assert TEST_BOT_TOKEN not in saved.text

        status = client.get("/api/telegram/status")
        assert status.status_code == 200
        assert status.json()["configured"] is True
        assert status.json()["audio_uploads"] == {"enabled": False}
        assert TEST_BOT_TOKEN not in status.text
        assert TEST_BOT_TOKEN not in application.openapi().__repr__()

    assert TEST_BOT_TOKEN in config_path.read_text(encoding="utf-8")
    assert TEST_BOT_TOKEN not in catalog_path.read_bytes().decode("latin1")
    restarted_settings = Settings(_env_file=config_path)
    assert restarted_settings.telegram_bot_token is not None
    assert str(restarted_settings.telegram_bot_token) == "**********"
    assert restarted_settings.telegram_bot_token.get_secret_value() == TEST_BOT_TOKEN


def test_pairing_code_requires_configuration_and_is_one_time_and_expiring(tmp_path: Path) -> None:
    catalog_path = tmp_path / "catalog.sqlite3"
    config_path = tmp_path / "local.env"
    now = [datetime(2026, 11, 17, tzinfo=timezone.utc)]
    application = create_app(
        _database_url(catalog_path),
        app_settings=Settings(_env_file=None),
        telegram_config_path=config_path,
        telegram_clock=lambda: now[0],
        telegram_transport_factory=_fake_transport_factory(FakeTelegramTransport()),
    )
    with TestClient(application) as client:
        assert client.post("/api/telegram/pairing-code").status_code == 409
        assert client.put("/api/telegram/config", json={"bot_token": TEST_BOT_TOKEN}).status_code == 200
        assert client.post("/api/telegram/worker/start").status_code == 200
        _eventually(lambda: assert_worker_running(client))
        created = client.post("/api/telegram/pairing-code")
        assert created.status_code == 201
        code = created.json()["code"]
        assert code not in client.get("/api/telegram/status").text

    service = _service(config_path, now)
    engine = build_engine(_database_url(catalog_path))
    with Session(engine) as session:
        assert service.record_start_update(
            session, update_id=100, chat_id=9001, user_id=7001, start_parameter=code, display_name="GreySkrene",
        ) == "pending_approval"
        session.commit()
        pending = session.scalar(select(TelegramChatPairing))
        assert pending is not None
        assert pending.status == "pending"
        assert not service.is_allowed(session, chat_id=9001, user_id=7001)

        # Poll retries cannot duplicate a request, and the same code cannot
        # pair a different chat after it has been consumed.
        assert service.record_start_update(
            session, update_id=100, chat_id=9001, user_id=7001, start_parameter=code,
        ) == "duplicate"
        assert service.record_start_update(
            session, update_id=101, chat_id=9002, user_id=7002, start_parameter=code,
        ) == "expired_or_used_code"
        session.commit()
        assert session.scalar(select(TelegramChatPairing).where(TelegramChatPairing.chat_id == "9002")) is None
        assert session.get(TelegramUpdateReceipt, 101) is not None

        next_code, _ = service.create_pairing_code(session)
        session.commit()
        now[0] += timedelta(minutes=16)
        assert service.record_start_update(
            session, update_id=102, chat_id=9003, user_id=7003, start_parameter=next_code,
        ) == "expired_or_used_code"
        session.commit()
        assert session.scalar(select(TelegramChatPairing).where(TelegramChatPairing.chat_id == "9003")) is None
        stored_code = session.scalar(select(TelegramPairingCode).where(TelegramPairingCode.code_digest.is_not(None)))
        assert stored_code is not None
        assert code != stored_code.code_digest
    engine.dispose()


def test_pairing_approval_and_revocation_form_an_identity_bound_allowlist(tmp_path: Path) -> None:
    catalog_path = tmp_path / "catalog.sqlite3"
    config_path = tmp_path / "local.env"
    now = [datetime(2026, 11, 17, tzinfo=timezone.utc)]
    application = create_app(
        _database_url(catalog_path),
        app_settings=Settings(_env_file=None),
        telegram_config_path=config_path,
        telegram_clock=lambda: now[0],
        telegram_transport_factory=_fake_transport_factory(FakeTelegramTransport()),
    )
    with TestClient(application) as client:
        assert client.put("/api/telegram/config", json={"bot_token": TEST_BOT_TOKEN}).status_code == 200
        assert client.post("/api/telegram/worker/start").status_code == 200
        _eventually(lambda: assert_worker_running(client))
        code = client.post("/api/telegram/pairing-code").json()["code"]

        service = _service(config_path, now)
        engine = build_engine(_database_url(catalog_path))
        with Session(engine) as session:
            assert service.record_start_update(
                session, update_id=200, chat_id=9101, user_id=7101, start_parameter=code, display_name="GreySkrene's iPhone",
            ) == "pending_approval"
            session.commit()
            pairing = session.scalar(select(TelegramChatPairing).where(TelegramChatPairing.chat_id == "9101"))
            assert pairing is not None
            pairing_id = pairing.id

        pending_status = client.get("/api/telegram/status").json()
        pending = pending_status["pairing"]["pending"]
        assert len(pending) == 1
        assert pending[0]["id"] == pairing_id
        assert pending[0]["display_name"] == "GreySkrene's iPhone"
        assert pending[0]["requested_at"]
        approved = client.post(f"/api/telegram/pairings/{pairing_id}/approve")
        assert approved.status_code == 200
        assert approved.json() == {"id": pairing_id, "status": "approved"}

        with Session(engine) as session:
            assert service.is_allowed(session, chat_id=9101, user_id=7101)
            assert not service.is_allowed(session, chat_id=9101, user_id=7102)

        revoked = client.delete(f"/api/telegram/pairings/{pairing_id}")
        assert revoked.status_code == 200
        assert revoked.json() == {"id": pairing_id, "status": "revoked"}
        with Session(engine) as session:
            assert not service.is_allowed(session, chat_id=9101, user_id=7101)
        engine.dispose()


def test_long_polling_acknowledges_valid_pairing_requests_and_never_replies_to_unknown_chats(tmp_path: Path) -> None:
    catalog_path = tmp_path / "catalog.sqlite3"
    config_path = tmp_path / "local.env"
    now = [datetime(2026, 11, 17, tzinfo=timezone.utc)]
    database_url = _database_url(catalog_path)
    fake = FakeTelegramTransport()
    application = create_app(
        database_url,
        app_settings=Settings(_env_file=None),
        telegram_config_path=config_path,
        telegram_clock=lambda: now[0],
        telegram_transport_factory=_fake_transport_factory(fake),
    )
    with TestClient(application) as client:
        assert client.put("/api/telegram/config", json={"bot_token": TEST_BOT_TOKEN}).status_code == 200
        service = _service(config_path, now)
        engine = build_engine(database_url)
        with Session(engine) as session:
            code, _ = service.create_pairing_code(session)
            session.commit()
        engine.dispose()
        fake.queue_updates({
            "update_id": 399,
            "message": {"chat": {"id": -99, "type": "group"}, "from": {"id": 54, "first_name": "Paired"}, "text": f"/start {code}"},
        }, {
            "update_id": 400,
            "message": {"chat": {"id": 43, "type": "private"}, "from": {"id": 54, "first_name": "Paired"}, "text": f"/start {code}"},
        }, {
            "update_id": 401,
            "message": {"chat": {"id": 44, "type": "private"}, "from": {"id": 55, "first_name": "Unknown"}, "text": "/start wrong-code"},
        })
        assert client.post("/api/telegram/worker/start").status_code == 200

        def receipt_recorded() -> None:
            engine = build_engine(database_url)
            try:
                with Session(engine) as session:
                    receipt = session.get(TelegramUpdateReceipt, 401)
                    assert receipt is not None
                    assert receipt.disposition == "rejected"
                    assert session.get(TelegramUpdateReceipt, 399).disposition == "ignored"
                    assert session.scalar(select(TelegramChatPairing).where(TelegramChatPairing.chat_id == "-99")) is None
                    paired = session.scalar(select(TelegramChatPairing).where(TelegramChatPairing.chat_id == "43"))
                    assert paired is not None
                    assert paired.status == "pending"
            finally:
                engine.dispose()

        _eventually(receipt_recorded)

        def pairing_acknowledged() -> None:
            assert fake.sent == [(
                "43",
                "Pairing request received. Local approval in Sirena is still required before this chat can access anything. "
                "Once approved, Sirena can manually send your Daily 10; its cards provide buttons for star ratings, Types 0–5, "
                "Background-to-Stunner, Complete, and Add note. Once approved, send /help for Daily 10, title search, and rating-based song picks.",
            )]

        _eventually(pairing_acknowledged)
        assert client.post("/api/telegram/worker/stop").status_code == 200

    # A fresh worker must resume after the persisted receipt, not reprocess it.
    second_transport = FakeTelegramTransport()
    configuration = TelegramConfiguration(config_path, SecretStr(TEST_BOT_TOKEN))
    pairing = TelegramPairingService(configuration, clock=lambda: now[0])
    engine = build_engine(database_url)
    # A dedicated session factory is required; this uses the test database.
    from sqlalchemy.orm import sessionmaker
    worker = TelegramLongPollWorker(
        configuration,
        pairing,
        sessionmaker(bind=engine, expire_on_commit=False, class_=Session),
        transport_factory=_fake_transport_factory(second_transport),
    )
    assert worker.start()
    _eventually(lambda: assert_offset(second_transport, 402))
    assert worker.stop()
    engine.dispose()


def assert_offset(transport: FakeTelegramTransport, expected: int) -> None:
    assert expected in transport.polls


def test_long_poll_worker_survives_failure_while_persisting_error_state(tmp_path: Path) -> None:
    """A diagnostic database write must never terminate Telegram polling."""
    config_path = tmp_path / "local.env"
    configuration = TelegramConfiguration(config_path, SecretStr(TEST_BOT_TOKEN))
    pairing = TelegramPairingService(configuration)
    database_url = _database_url(tmp_path / "catalog.sqlite3")
    upgrade_database(database_url)
    engine = build_engine(database_url)
    from sqlalchemy.orm import sessionmaker

    worker = TelegramLongPollWorker(
        configuration,
        pairing,
        sessionmaker(bind=engine, expire_on_commit=False, class_=Session),
        transport_factory=_fake_transport_factory(FakeTelegramTransport()),
    )
    polls = [0]
    retried = threading.Event()

    def failing_poll() -> int:
        polls[0] += 1
        if polls[0] >= 2:
            retried.set()
        raise sqlite3.OperationalError("database is locked")

    def failing_error_record(_error: Exception) -> None:
        raise sqlite3.OperationalError("database is locked")

    worker.poll_once = failing_poll  # type: ignore[method-assign]
    worker._record_error = failing_error_record  # type: ignore[method-assign]
    try:
        assert worker.start()
        assert retried.wait(3), "worker thread died instead of retrying"
        assert worker.is_running
    finally:
        assert worker.stop()
        engine.dispose()


def test_bot_api_transport_uploads_generic_multipart_mp3_then_reuses_file_id(tmp_path: Path) -> None:
    """The initial request has derived bytes, while reuse sends no local path."""
    attachment = tmp_path / "local-only-derived-name.mp3"
    attachment.write_bytes(b"derived-mp3-bytes")
    captured = []

    class Response:
        def __enter__(self):
            return self

        def __exit__(self, *_args):
            return None

        def read(self):
            return b'{"ok": true, "result": {"message_id": 77, "audio": {"file_id": "tg-file", "file_unique_id": "tg-unique"}}}'

    def fake_urlopen(request, timeout):
        captured.append((request, timeout))
        return Response()

    configuration = TelegramConfiguration(tmp_path / "telegram.env", SecretStr(TEST_BOT_TOKEN))
    transport = TelegramBotApiTransport(configuration)
    with patch("app.telegram.urlopen", fake_urlopen):
        uploaded = transport.send_audio(
            chat_id="123", audio=attachment, caption="Daily 10 — 1/10", title="A Song", performer="GreySkrene",
            filename="A Song.mp3", inline_keyboard=[[{"text": "★5", "callback_data": "opaque"}]],
        )
        reused = transport.send_audio(
            chat_id="123", audio="tg-file", caption="Daily 10 — 2/10", title="A Song", performer="GreySkrene", filename="A Song.mp3",
        )

    assert uploaded == TelegramAudioDelivery(77, "tg-file", "tg-unique")
    assert reused == TelegramAudioDelivery(77, "tg-file", "tg-unique")
    multipart_request, _timeout = captured[0]
    assert multipart_request.get_header("Content-type").startswith("multipart/form-data; boundary=")
    body = multipart_request.data
    assert b'filename="A Song.mp3"' in body
    assert b'name="title"' in body and b"A Song" in body
    assert b'name="performer"' in body and b"GreySkrene" in body
    assert b"derived-mp3-bytes" in body
    assert str(attachment).encode("utf-8") not in body
    assert TEST_BOT_TOKEN.encode("utf-8") not in body
    reused_request, _timeout = captured[1]
    assert reused_request.get_header("Content-type") == "application/json"
    assert b'"audio": "tg-file"' in reused_request.data
    assert b'"title": "A Song"' in reused_request.data
    assert b'"performer": "GreySkrene"' in reused_request.data


def assert_worker_running(client: TestClient) -> None:
    status = client.get("/api/telegram/status").json()["worker"]
    assert status["state"] == "running"
    assert status["long_polling_ready"] is True


def test_manual_daily_ten_sends_only_to_approved_pairings_and_never_changes_media(tmp_path: Path) -> None:
    catalog_path = tmp_path / "catalog.sqlite3"
    config_path = tmp_path / "local.env"
    media_root = tmp_path / "media"
    paths = []
    for index in range(10):
        path = media_root / "Daily" / f"song-{index}.wav"
        write_wav(path, comment=f"Suno id 00000000-0000-4000-8000-{index:012d}")
        paths.append(path)
    originals = [path.read_bytes() for path in paths]
    fake = FakeTelegramTransport()
    application = create_app(
        _database_url(catalog_path),
        app_settings=Settings(_env_file=None, telegram_listening_base_url="http://192.168.1.50:8000"),
        telegram_config_path=config_path,
        telegram_transport_factory=_fake_transport_factory(fake),
        telegram_sleeper=lambda _seconds: None,
    )
    with TestClient(application) as client:
        root = client.post("/api/library-roots", json={"display_name": "test", "path": str(media_root)}).json()
        assert client.post("/api/scans", json={"library_root_id": root["id"], "mode": "sample", "sample_limit": 25}).status_code == 201
        assert client.put("/api/telegram/config", json={"bot_token": TEST_BOT_TOKEN}).status_code == 200
        assert client.post("/api/telegram/worker/start").status_code == 200
        _eventually(lambda: assert_worker_running(client))

        service = _service(config_path, [datetime(2026, 11, 17, tzinfo=timezone.utc)])
        engine = build_engine(_database_url(catalog_path))
        with Session(engine) as session:
            code, _ = service.create_pairing_code(session)
            service.record_start_update(session, update_id=600, chat_id=123, user_id=321, start_parameter=code, display_name="Approved")
            session.commit()
            pairing = session.scalar(select(TelegramChatPairing).where(TelegramChatPairing.chat_id == "123"))
            assert pairing is not None
            pairing_id = pairing.id
        assert client.post(f"/api/telegram/pairings/{pairing_id}/approve").status_code == 200

        sent = client.post("/api/telegram/daily-10/send", json={"date": "2026-11-17"})
        assert sent.status_code == 200, sent.text
        assert sent.json() == {"date": "2026-11-17", "approved_chats": 1, "cards_sent": 10, "listening_links_included": True}
        assert len(fake.sent) == 10
        assert {chat_id for chat_id, _card in fake.sent} == {"123"}
        assert all("Suno: https://suno.com/song/" in card for _chat, card in fake.sent)
        assert all("Listen in Sirena: http://192.168.1.50:8000/api/generations/" in card for _chat, card in fake.sent)
        assert [path.read_bytes() for path in paths] == originals

        # Callback data is an opaque action id, tied to the approved exact
        # identity and persisted card. Applying it uses normal annotation
        # history, and replaying the same callback cannot create another edit.
        with Session(engine) as session:
            card = session.scalar(select(TelegramDailyCard).order_by(TelegramDailyCard.created_at))
            assert card is not None and card.telegram_message_id == 1
            action = session.scalar(select(TelegramCallbackAction).where(
                TelegramCallbackAction.card_id == card.id,
                TelegramCallbackAction.action_kind == "rating",
                TelegramCallbackAction.action_value == 4,
            ))
            assert action is not None and len(action.id.encode("utf-8")) <= 64
            generation_id = card.generation_id
        callback = {
            "update_id": 701,
            "callback_query": {"id": "rating-one", "from": {"id": 321}, "data": action.id,
                "message": {"message_id": 1, "chat": {"id": 123, "type": "private"}}},
        }
        fake.queue_updates(callback)

        def rating_saved() -> None:
            with Session(engine) as session:
                generation = session.get(Generation, generation_id)
                assert generation is not None and generation.personal_rating == 4
                assert session.scalar(select(AnnotationEvent).where(AnnotationEvent.generation_id == generation_id)) is not None
        _eventually(rating_saved)
        _eventually(lambda: assert_card_edit_position(fake))
        fake.queue_updates({**callback, "update_id": 702, "callback_query": {**callback["callback_query"], "id": "rating-replay"}})
        _eventually(lambda: assert_callback_receipt(engine, 702, "replay"))
        with Session(engine) as session:
            assert session.scalar(select(AnnotationEvent).where(AnnotationEvent.generation_id == generation_id).order_by(AnnotationEvent.revision.desc()).limit(1)) is not None
            assert session.scalar(select(TelegramCallbackAction).where(TelegramCallbackAction.id == action.id)).result == "applied"

        # An approved card can open a short explicit note flow; only a reply to
        # that card (or this pending action) reaches the generation notes.
        with Session(engine) as session:
            note_action = session.scalar(select(TelegramCallbackAction).where(
                TelegramCallbackAction.card_id == card.id,
                TelegramCallbackAction.action_kind == "add_note",
                TelegramCallbackAction.processed_at.is_(None),
            ))
            assert note_action is not None
        fake.queue_updates({
            "update_id": 703,
            "callback_query": {"id": "note-open", "from": {"id": 321}, "data": note_action.id,
                "message": {"message_id": 1, "chat": {"id": 123, "type": "private"}}},
        }, {
            "update_id": 704,
            "message": {"chat": {"id": 123, "type": "private"}, "from": {"id": 321}, "text": "Love the bridge",
                "reply_to_message": {"message_id": 1}},
        })
        _eventually(lambda: assert_note_saved(engine, generation_id, "Love the bridge"))
        engine.dispose()


def assert_callback_receipt(engine, update_id: int, disposition: str) -> None:
    with Session(engine) as session:
        receipt = session.get(TelegramUpdateReceipt, update_id)
        assert receipt is not None and receipt.disposition == disposition


def assert_card_edit_position(transport: FakeTelegramTransport) -> None:
    assert transport.edits
    assert "Daily 10 — 1/10" in transport.edits[-1][2]
    assert "0/10" not in transport.edits[-1][2]


def assert_note_saved(engine, generation_id: str, text: str) -> None:
    with Session(engine) as session:
        generation = session.get(Generation, generation_id)
        receipt = session.get(TelegramUpdateReceipt, 704)
        assert generation is not None and generation.notes is not None and text in generation.notes, (
            None if receipt is None else receipt.disposition
        )


def _daily_delivery_app(tmp_path: Path, fake: FakeTelegramTransport):
    catalog_path, config_path, media_root = tmp_path / "catalog.sqlite3", tmp_path / "local.env", tmp_path / "media"
    for index in range(10):
        write_wav(media_root / "Daily" / f"song-{index}.wav", comment=f"Suno id 00000000-0000-4000-8000-{index:012d}")
    application = create_app(
        _database_url(catalog_path), app_settings=Settings(_env_file=None), telegram_config_path=config_path,
        telegram_transport_factory=_fake_transport_factory(fake), telegram_sleeper=lambda _seconds: None,
    )
    return application, catalog_path, config_path, media_root


def _approve_pairing(client: TestClient, catalog_path: Path, config_path: Path, *, update_id: int, chat_id: int, user_id: int) -> str:
    service = _service(config_path, [datetime(2026, 11, 17, tzinfo=timezone.utc)])
    engine = build_engine(_database_url(catalog_path))
    try:
        with Session(engine) as session:
            code, _ = service.create_pairing_code(session)
            service.record_start_update(session, update_id=update_id, chat_id=chat_id, user_id=user_id, start_parameter=code)
            session.commit()
            pairing = session.scalar(select(TelegramChatPairing).where(TelegramChatPairing.chat_id == str(chat_id)))
            assert pairing is not None
            pairing_id = pairing.id
        assert client.post(f"/api/telegram/pairings/{pairing_id}/approve").status_code == 200
        return pairing_id
    finally:
        engine.dispose()


def test_daily_delivery_retry_sends_only_cards_without_a_persisted_receipt(tmp_path: Path) -> None:
    fake = FakeTelegramTransport()
    fake.fail_after = 3
    application, catalog_path, config_path, media_root = _daily_delivery_app(tmp_path, fake)
    with TestClient(application) as client:
        root = client.post("/api/library-roots", json={"display_name": "test", "path": str(media_root)}).json()
        assert client.post("/api/scans", json={"library_root_id": root["id"], "mode": "sample", "sample_limit": 25}).status_code == 201
        assert client.put("/api/telegram/config", json={"bot_token": TEST_BOT_TOKEN}).status_code == 200
        assert client.post("/api/telegram/worker/start").status_code == 200
        _eventually(lambda: assert_worker_running(client))
        _approve_pairing(client, catalog_path, config_path, update_id=801, chat_id=801, user_id=901)
        failed = client.post("/api/telegram/daily-10/send", json={"date": "2026-11-17"})
        assert failed.status_code == 502
        assert len(fake.sent) == 3
        fake.fail_after = None
        retried = client.post("/api/telegram/daily-10/send", json={"date": "2026-11-17"})
        assert retried.status_code == 200
        assert retried.json()["cards_sent"] == 7
        assert len(fake.sent) == 10


def test_opt_in_daily_audio_uploads_preserve_sources_and_reuse_durable_file_ids(tmp_path: Path) -> None:
    """Derived MP3s are opt-in; later Daily 10 cards use Telegram file IDs."""
    fake = FakeTelegramTransport()
    catalog_path, config_path, media_root = tmp_path / "catalog.sqlite3", tmp_path / "local.env", tmp_path / "media"
    source_paths = []
    for index in range(10):
        path = media_root / "Daily" / f"song-{index}.wav"
        write_wav(path, comment=f"Suno id 00000000-0000-4000-8000-{index:012d}")
        source_paths.append(path)
    originals = [(path.read_bytes(), path.stat().st_mtime_ns) for path in source_paths]
    application = create_app(
        _database_url(catalog_path),
        app_settings=Settings(_env_file=None, data_dir=tmp_path / "data", telegram_audio_upload_enabled=True),
        telegram_config_path=config_path,
        telegram_transport_factory=_fake_transport_factory(fake),
        telegram_sleeper=lambda _seconds: None,
    )
    with TestClient(application) as client:
        root = client.post("/api/library-roots", json={"display_name": "test", "path": str(media_root)}).json()
        assert client.post("/api/scans", json={"library_root_id": root["id"], "mode": "sample", "sample_limit": 25}).status_code == 201
        assert client.put("/api/telegram/config", json={"bot_token": TEST_BOT_TOKEN}).status_code == 200
        assert client.post("/api/telegram/worker/start").status_code == 200
        _eventually(lambda: assert_worker_running(client))
        _approve_pairing(client, catalog_path, config_path, update_id=850, chat_id=850, user_id=851)

        original_prepare = TelegramAudioPreparer.prepare
        lock_probe_completed = [False]

        def prepare_after_concurrent_write(preparer, source):
            if not lock_probe_completed[0]:
                # The Daily 10 card/action inserts must be committed before
                # slow conversion begins, or this independent writer fails
                # with the same lock that killed the live Telegram worker.
                with sqlite3.connect(catalog_path, timeout=1) as connection:
                    connection.execute("UPDATE telegram_worker_state SET last_error = NULL WHERE id = 1")
                    connection.commit()
                lock_probe_completed[0] = True
            return original_prepare(preparer, source)

        with patch.object(TelegramAudioPreparer, "prepare", prepare_after_concurrent_write):
            first = client.post("/api/telegram/daily-10/send", json={"date": "2026-11-17"})
        assert first.status_code == 200, first.text
        assert lock_probe_completed == [True]
        assert first.json()["audio_cards_sent"] == 10
        assert first.json()["audio_fallback_cards"] == 0
        assert len(fake.audio_sent) == 10
        assert all(isinstance(audio, Path) for _chat, audio, _caption in fake.audio_sent)
        assert all(performer == "GreySkrene" for _title, performer, _filename in fake.audio_metadata)
        assert all(title and filename.endswith(".mp3") and filename != "sirena.mp3" for title, _performer, filename in fake.audio_metadata)
        assert all(path.parent == tmp_path / "data" / "telegram-audio" for _chat, path, _caption in fake.audio_sent if isinstance(path, Path))
        assert [(path.read_bytes(), path.stat().st_mtime_ns) for path in source_paths] == originals

        engine = build_engine(_database_url(catalog_path))
        try:
            with Session(engine) as session:
                assert session.scalar(select(func.count()).select_from(TelegramAudioUpload)) == 10
                persisted_file_ids = set(session.scalars(select(TelegramAudioUpload.telegram_file_id)).all())
                stale_cache_key = session.scalar(select(TelegramAudioUpload.cache_key).limit(1))
                assert stale_cache_key is not None
                stale_upload = session.get(TelegramAudioUpload, stale_cache_key)
                assert stale_upload is not None
                # Simulate a token rotation: the old bot's file ID must not be
                # sent by the configured bot.
                stale_upload.bot_token_fingerprint = "old-bot"
                card = session.scalar(select(TelegramDailyCard).order_by(TelegramDailyCard.created_at))
                assert card is not None and card.telegram_message_id is not None
                action = session.scalar(select(TelegramCallbackAction).where(
                    TelegramCallbackAction.card_id == card.id,
                    TelegramCallbackAction.action_kind == "rating",
                    TelegramCallbackAction.action_value == 5,
                ))
                assert action is not None
                action_id, card_message_id = action.id, card.telegram_message_id
                session.commit()
            # A rating on an audio card updates the caption, not a text-only
            # message field (which Telegram rejects for media captions).
            fake.queue_updates({
                "update_id": 851,
                "callback_query": {"id": "audio-rating", "from": {"id": 851}, "data": action_id,
                    "message": {"message_id": card_message_id, "chat": {"id": 850, "type": "private"}}},
            })
            _eventually(lambda: assert_audio_caption_edit(fake))
            second = client.post("/api/telegram/daily-10/send", json={"date": "2026-11-18"})
            assert second.status_code == 200, second.text
            assert second.json()["audio_cards_sent"] == 10
            assert len(fake.audio_sent) == 20
            reused = [audio for _chat, audio, _caption in fake.audio_sent[10:]]
            assert sum(isinstance(audio, Path) for audio in reused) == 1
            assert {audio for audio in reused if isinstance(audio, str)} <= persisted_file_ids
            with Session(engine) as session:
                assert session.scalar(select(func.count()).select_from(TelegramAudioUpload)) == 10
                assert session.get(TelegramAudioUpload, stale_cache_key).bot_token_fingerprint != "old-bot"

            # Telegram can reject a previously accepted file ID. The worker
            # retries that one card from the derived cache and refreshes the
            # durable file handle, without duplicating a delivered card.
            fake.reject_cached_audio_once = True
            third = client.post("/api/telegram/daily-10/send", json={"date": "2026-11-19"})
            assert third.status_code == 200, third.text
            reuploaded = [audio for _chat, audio, _caption in fake.audio_sent[20:]]
            assert len(reuploaded) == 10
            assert sum(isinstance(audio, Path) for audio in reuploaded) == 1
        finally:
            engine.dispose()


def assert_audio_caption_edit(transport: FakeTelegramTransport) -> None:
    assert transport.caption_edits
    assert "Saved from Telegram." in transport.caption_edits[-1][2]


def test_daily_delivery_rechecks_revocation_before_each_paced_card(tmp_path: Path) -> None:
    fake = FakeTelegramTransport()
    application, catalog_path, config_path, media_root = _daily_delivery_app(tmp_path, fake)
    with TestClient(application) as client:
        root = client.post("/api/library-roots", json={"display_name": "test", "path": str(media_root)}).json()
        assert client.post("/api/scans", json={"library_root_id": root["id"], "mode": "sample", "sample_limit": 25}).status_code == 201
        assert client.put("/api/telegram/config", json={"bot_token": TEST_BOT_TOKEN}).status_code == 200
        assert client.post("/api/telegram/worker/start").status_code == 200
        _eventually(lambda: assert_worker_running(client))
        first_id = _approve_pairing(client, catalog_path, config_path, update_id=811, chat_id=811, user_id=911)
        _approve_pairing(client, catalog_path, config_path, update_id=812, chat_id=812, user_id=912)
        revoked = False

        def revoke_after_first(chat_id: str) -> None:
            nonlocal revoked
            if chat_id == "811" and not revoked:
                revoked = True
                assert client.delete(f"/api/telegram/pairings/{first_id}").status_code == 200
        fake.on_send = revoke_after_first
        response = client.post("/api/telegram/daily-10/send", json={"date": "2026-11-17"})
        assert response.status_code == 200
        assert [chat_id for chat_id, _text in fake.sent].count("811") == 1
        assert [chat_id for chat_id, _text in fake.sent].count("812") == 10


def test_approved_chat_commands_reply_and_daily_retries_without_duplicate_cards(tmp_path: Path) -> None:
    fake = FakeTelegramTransport()
    application, catalog_path, config_path, media_root = _daily_delivery_app(tmp_path, fake)
    with TestClient(application) as client:
        root = client.post("/api/library-roots", json={"display_name": "test", "path": str(media_root)}).json()
        assert client.post("/api/scans", json={"library_root_id": root["id"], "mode": "sample", "sample_limit": 25}).status_code == 201
        assert client.put("/api/telegram/config", json={"bot_token": TEST_BOT_TOKEN}).status_code == 200
        assert client.post("/api/telegram/worker/start").status_code == 200
        _eventually(lambda: assert_worker_running(client))
        _approve_pairing(client, catalog_path, config_path, update_id=901, chat_id=901, user_id=902)

        fake.queue_updates(
            {"update_id": 902, "message": {"chat": {"id": 901, "type": "private"}, "from": {"id": 902}, "text": "/help"}},
            {"update_id": 903, "message": {"chat": {"id": 901, "type": "private"}, "from": {"id": 902}, "text": "/status"}},
            {"update_id": 904, "message": {"chat": {"id": 901, "type": "private"}, "from": {"id": 902}, "text": "/wat"}},
            # A message in the approved chat from a different Telegram user
            # remains silent and cannot access catalog actions.
            {"update_id": 905, "message": {"chat": {"id": 901, "type": "private"}, "from": {"id": 999}, "text": "/help"}},
        )

        def command_replies_sent() -> None:
            assert len(fake.sent) == 3
            assert all(chat_id == "901" for chat_id, _text in fake.sent)
            assert "/daily" in fake.sent[0][1]
            assert "Today’s Daily 10: 0/10" in fake.sent[1][1]
            assert "/help" in fake.sent[2][1]
        _eventually(command_replies_sent)
        engine = build_engine(_database_url(catalog_path))
        try:
            _eventually(lambda: assert_callback_receipt(engine, 905, "ignored"))
        finally:
            engine.dispose()

        fake.queue_updates({"update_id": 906, "message": {"chat": {"id": 901, "type": "private"}, "from": {"id": 902}, "text": "/daily"}})

        def first_daily_command_delivered() -> None:
            assert len(fake.sent) == 14
            assert all(keyboard is not None for keyboard in fake.keyboards[3:13])
            assert "10 Daily 10 cards" in fake.sent[-1][1]
        _eventually(first_daily_command_delivered)

        # A second request reaches the same durable delivery records: no card
        # is duplicated, but the user receives confirmation of that fact.
        fake.queue_updates({"update_id": 907, "message": {"chat": {"id": 901, "type": "private"}, "from": {"id": 902}, "text": "/daily"}})
        _eventually(lambda: assert_daily_retry_confirmation(fake))
        engine = build_engine(_database_url(catalog_path))
        try:
            with Session(engine) as session:
                assert session.scalar(select(func.count()).select_from(TelegramDailyCard)) == 10
                assert session.get(TelegramUpdateReceipt, 906).disposition == "command_daily"
                assert session.get(TelegramUpdateReceipt, 907).disposition == "command_daily"
        finally:
            engine.dispose()


def test_approved_commands_search_titles_and_make_deterministic_rating_picks_without_touching_media(tmp_path: Path) -> None:
    fake = FakeTelegramTransport()
    application, catalog_path, config_path, media_root = _daily_delivery_app(tmp_path, fake)
    source_paths = [media_root / "Daily" / f"song-{index}.wav" for index in range(10)]
    originals = [(path.read_bytes(), path.stat().st_mtime_ns) for path in source_paths]
    with TestClient(application) as client:
        root = client.post("/api/library-roots", json={"display_name": "test", "path": str(media_root)}).json()
        assert client.post("/api/scans", json={"library_root_id": root["id"], "mode": "sample", "sample_limit": 25}).status_code == 201
        engine = build_engine(_database_url(catalog_path))
        try:
            with Session(engine) as session:
                pick = session.scalar(select(Generation).order_by(Generation.id))
                assert pick is not None
                pick.title, pick.personal_rating = "Midnight Signal", 5
                session.commit()
        finally:
            engine.dispose()
        assert client.put("/api/telegram/config", json={"bot_token": TEST_BOT_TOKEN}).status_code == 200
        assert client.post("/api/telegram/worker/start").status_code == 200
        _eventually(lambda: assert_worker_running(client))
        _approve_pairing(client, catalog_path, config_path, update_id=920, chat_id=920, user_id=921)
        fake.queue_updates(
            {"update_id": 921, "message": {"chat": {"id": 920, "type": "private"}, "from": {"id": 921}, "text": "/help"}},
            {"update_id": 922, "message": {"chat": {"id": 920, "type": "private"}, "from": {"id": 921}, "text": "/find Midnight"}},
            {"update_id": 923, "message": {"chat": {"id": 920, "type": "private"}, "from": {"id": 921}, "text": "/recommend 5"}},
            {"update_id": 924, "message": {"chat": {"id": 920, "type": "private"}, "from": {"id": 921}, "text": "/recommend anything"}},
        )

        def replies_arrived() -> None:
            assert len(fake.sent) == 4
            assert "/find words" in fake.sent[0][1] and "playable audio when uploads are enabled" in fake.sent[0][1]
            assert "Midnight Signal" in fake.sent[1][1]
            assert "Today’s text-only ★5+ pick" in fake.sent[2][1] and "Midnight Signal" in fake.sent[2][1]
            assert "Try /recommend" in fake.sent[3][1]
        _eventually(replies_arrived)
        assert [(path.read_bytes(), path.stat().st_mtime_ns) for path in source_paths] == originals
        engine = build_engine(_database_url(catalog_path))
        try:
            with Session(engine) as session:
                assert session.get(TelegramUpdateReceipt, 922).disposition == "command_find"
                assert session.get(TelegramUpdateReceipt, 923).disposition == "command_recommend"
                assert session.get(TelegramUpdateReceipt, 924).disposition == "command_recommend_usage"
        finally:
            engine.dispose()


def test_approved_plain_text_catalog_requests_are_read_only_and_replay_safe(tmp_path: Path) -> None:
    fake = FakeTelegramTransport()
    application, catalog_path, config_path, media_root = _daily_delivery_app(tmp_path, fake)
    source_paths = [media_root / "Daily" / f"song-{index}.wav" for index in range(10)]
    originals = [(path.read_bytes(), path.stat().st_mtime_ns) for path in source_paths]
    with TestClient(application) as client:
        root = client.post("/api/library-roots", json={"display_name": "test", "path": str(media_root)}).json()
        assert client.post("/api/scans", json={"library_root_id": root["id"], "mode": "sample", "sample_limit": 25}).status_code == 201
        engine = build_engine(_database_url(catalog_path))
        try:
            with Session(engine) as session:
                generations = session.scalars(select(Generation).order_by(Generation.id)).all()
                assert len(generations) == 10
                generations[0].title, generations[0].personal_rating = "Ocean Signal", 5
                for generation in generations[:3]:
                    session.add(GenerationType(generation_id=generation.id, type_value=2, source="test"))
                session.add(Collection(name="Phone picks"))
                session.commit()
        finally:
            engine.dispose()
        assert client.put("/api/telegram/config", json={"bot_token": TEST_BOT_TOKEN}).status_code == 200
        assert client.post("/api/telegram/worker/start").status_code == 200
        _eventually(lambda: assert_worker_running(client))
        _approve_pairing(client, catalog_path, config_path, update_id=940, chat_id=940, user_id=941)
        fake.queue_updates(
            {"update_id": 941, "message": {"chat": {"id": 940, "type": "private"}, "from": {"id": 941}, "text": "give me a five-star song"}},
            {"update_id": 942, "message": {"chat": {"id": 940, "type": "private"}, "from": {"id": 941}, "text": "send three Type 2 songs"}},
            {"update_id": 943, "message": {"chat": {"id": 940, "type": "private"}, "from": {"id": 941}, "text": "find Ocean"}},
            {"update_id": 944, "message": {"chat": {"id": 940, "type": "private"}, "from": {"id": 941}, "text": "show collections"}},
            {"update_id": 945, "message": {"chat": {"id": 940, "type": "private"}, "from": {"id": 941}, "text": "is Sirena connected?"}},
            {"update_id": 946, "message": {"chat": {"id": 940, "type": "private"}, "from": {"id": 941}, "text": "something chill like an artist"}},
            {"update_id": 947, "message": {"chat": {"id": 940, "type": "private"}, "from": {"id": 941}, "text": "mark this song complete"}},
            # A different Telegram identity in the approved private chat is
            # silent, and an old update is a receipt-only replay.
            {"update_id": 948, "message": {"chat": {"id": 940, "type": "private"}, "from": {"id": 999}, "text": "find Ocean"}},
            {"update_id": 943, "message": {"chat": {"id": 940, "type": "private"}, "from": {"id": 941}, "text": "find Ocean"}},
        )

        def replies_arrived() -> None:
            assert len(fake.sent) == 7
            assert "Ocean Signal" in fake.sent[0][1] and "Text-only recommendations" in fake.sent[0][1]
            assert fake.sent[1][1].count("•") == 3 and "Type 2" in fake.sent[1][1]
            assert "Ocean Signal" in fake.sent[2][1]
            assert "Phone picks" in fake.sent[3][1]
            assert "Sirena is connected" in fake.sent[4][1]
            assert "do not have reliable audio-similarity" in fake.sent[5][1]
            assert "secure controls" in fake.sent[6][1]
        _eventually(replies_arrived)
        assert [(path.read_bytes(), path.stat().st_mtime_ns) for path in source_paths] == originals
        engine = build_engine(_database_url(catalog_path))
        try:
            with Session(engine) as session:
                assert session.get(TelegramUpdateReceipt, 941).disposition == "intent_recommend"
                assert session.get(TelegramUpdateReceipt, 943).disposition == "intent_find"
                assert session.get(TelegramUpdateReceipt, 944).disposition == "intent_collections"
                assert session.get(TelegramUpdateReceipt, 945).disposition == "intent_status"
                assert session.get(TelegramUpdateReceipt, 946).disposition == "intent_clarify"
                assert session.get(TelegramUpdateReceipt, 947).disposition == "intent_clarify"
                assert session.get(TelegramUpdateReceipt, 948).disposition == "ignored"
                assert session.scalar(select(func.count()).select_from(TelegramUpdateReceipt).where(TelegramUpdateReceipt.update_id == 943)) == 1
        finally:
            engine.dispose()


def test_approved_plain_help_matches_slash_help_and_preserves_identity_and_replay_guards(tmp_path: Path) -> None:
    fake = FakeTelegramTransport()
    application, catalog_path, config_path, media_root = _daily_delivery_app(tmp_path, fake)
    source_paths = [media_root / "Daily" / f"song-{index}.wav" for index in range(10)]
    originals = [(path.read_bytes(), path.stat().st_mtime_ns) for path in source_paths]
    with TestClient(application) as client:
        root = client.post("/api/library-roots", json={"display_name": "test", "path": str(media_root)}).json()
        assert client.post("/api/scans", json={"library_root_id": root["id"], "mode": "sample", "sample_limit": 25}).status_code == 201
        assert client.put("/api/telegram/config", json={"bot_token": TEST_BOT_TOKEN}).status_code == 200
        assert client.post("/api/telegram/worker/start").status_code == 200
        _eventually(lambda: assert_worker_running(client))
        _approve_pairing(client, catalog_path, config_path, update_id=950, chat_id=950, user_id=951)
        slash_help = {"update_id": 951, "message": {"chat": {"id": 950, "type": "private"}, "from": {"id": 951}, "text": "/help"}}
        plain_help = {"update_id": 952, "message": {"chat": {"id": 950, "type": "private"}, "from": {"id": 951}, "text": "  HeLp  "}}
        fake.queue_updates(
            slash_help,
            plain_help,
            plain_help,
            {"update_id": 953, "message": {"chat": {"id": 950, "type": "private"}, "from": {"id": 999}, "text": "help"}},
        )

        def help_replies_arrived() -> None:
            assert len(fake.sent) == 2
            assert fake.sent[0][1] == fake.sent[1][1]
            reply = fake.sent[0][1]
            assert "find a title" in reply
            assert "rating, Type, or Background-to-Stunner" in reply
            assert "show collections" in reply and "whether Sirena is connected" in reply
            assert "send today’s ten" in reply
            assert all(command in reply for command in ("/daily", "/status", "/find", "/recommend", "/help"))
            assert "Search and recommendation replies are text-only" in reply
            assert "/daily delivers playable audio when uploads are enabled" in reply
            assert "after you choose Add note" in reply
        _eventually(help_replies_arrived)
        assert [(path.read_bytes(), path.stat().st_mtime_ns) for path in source_paths] == originals
        engine = build_engine(_database_url(catalog_path))
        try:
            with Session(engine) as session:
                assert session.get(TelegramUpdateReceipt, 951).disposition == "command_help"
                assert session.get(TelegramUpdateReceipt, 952).disposition == "intent_help"
                assert session.get(TelegramUpdateReceipt, 953).disposition == "ignored"
                assert session.scalar(select(func.count()).select_from(TelegramUpdateReceipt).where(TelegramUpdateReceipt.update_id == 952)) == 1
        finally:
            engine.dispose()


def test_pending_add_note_treats_plain_help_as_the_note(tmp_path: Path) -> None:
    fake = FakeTelegramTransport()
    application, catalog_path, config_path, media_root = _daily_delivery_app(tmp_path, fake)
    source_paths = [media_root / "Daily" / f"song-{index}.wav" for index in range(10)]
    originals = [(path.read_bytes(), path.stat().st_mtime_ns) for path in source_paths]
    with TestClient(application) as client:
        root = client.post("/api/library-roots", json={"display_name": "test", "path": str(media_root)}).json()
        assert client.post("/api/scans", json={"library_root_id": root["id"], "mode": "sample", "sample_limit": 25}).status_code == 201
        assert client.put("/api/telegram/config", json={"bot_token": TEST_BOT_TOKEN}).status_code == 200
        assert client.post("/api/telegram/worker/start").status_code == 200
        _eventually(lambda: assert_worker_running(client))
        _approve_pairing(client, catalog_path, config_path, update_id=970, chat_id=970, user_id=971)
        assert client.post("/api/telegram/daily-10/send", json={"date": "2026-11-17"}).status_code == 200
        assert len(fake.sent) == 10
        engine = build_engine(_database_url(catalog_path))
        try:
            with Session(engine) as session:
                card = session.scalar(select(TelegramDailyCard).order_by(TelegramDailyCard.created_at))
                assert card is not None and card.telegram_message_id == 1
                note_action = session.scalar(select(TelegramCallbackAction).where(
                    TelegramCallbackAction.card_id == card.id,
                    TelegramCallbackAction.action_kind == "add_note",
                    TelegramCallbackAction.processed_at.is_(None),
                ))
                assert note_action is not None
                generation_id, action_id = card.generation_id, note_action.id
            fake.queue_updates(
                {"update_id": 971, "callback_query": {"id": "plain-help-note-open", "from": {"id": 971}, "data": action_id,
                    "message": {"message_id": 1, "chat": {"id": 970, "type": "private"}}}},
                {"update_id": 972, "message": {"chat": {"id": 970, "type": "private"}, "from": {"id": 971}, "text": "  help  "}},
            )

            def help_note_saved() -> None:
                with Session(engine) as session:
                    generation = session.get(Generation, generation_id)
                    receipt = session.get(TelegramUpdateReceipt, 972)
                    assert generation is not None and generation.notes is not None and generation.notes.strip() == "help"
                    assert receipt is not None and receipt.disposition == "note_saved"
                assert len(fake.sent) == 10
            _eventually(help_note_saved)
        finally:
            engine.dispose()
        assert [(path.read_bytes(), path.stat().st_mtime_ns) for path in source_paths] == originals


def test_approved_plain_text_daily_request_uses_existing_receipts(tmp_path: Path) -> None:
    fake = FakeTelegramTransport()
    application, catalog_path, config_path, media_root = _daily_delivery_app(tmp_path, fake)
    source_paths = [media_root / "Daily" / f"song-{index}.wav" for index in range(10)]
    originals = [(path.read_bytes(), path.stat().st_mtime_ns) for path in source_paths]
    with TestClient(application) as client:
        root = client.post("/api/library-roots", json={"display_name": "test", "path": str(media_root)}).json()
        assert client.post("/api/scans", json={"library_root_id": root["id"], "mode": "sample", "sample_limit": 25}).status_code == 201
        assert client.put("/api/telegram/config", json={"bot_token": TEST_BOT_TOKEN}).status_code == 200
        assert client.post("/api/telegram/worker/start").status_code == 200
        _eventually(lambda: assert_worker_running(client))
        _approve_pairing(client, catalog_path, config_path, update_id=960, chat_id=960, user_id=961)
        request = {"update_id": 961, "message": {"chat": {"id": 960, "type": "private"}, "from": {"id": 961}, "text": "send today’s ten"}}
        fake.queue_updates(request, request)

        def daily_arrived_once() -> None:
            assert len(fake.sent) == 11
            assert "Today’s Daily 10 is ready" in fake.sent[-1][1]
        _eventually(daily_arrived_once)
        assert [(path.read_bytes(), path.stat().st_mtime_ns) for path in source_paths] == originals
        engine = build_engine(_database_url(catalog_path))
        try:
            with Session(engine) as session:
                assert session.get(TelegramUpdateReceipt, 961).disposition == "intent_daily"
                assert session.scalar(select(func.count()).select_from(TelegramDailyCard)) == 10
        finally:
            engine.dispose()


def assert_daily_retry_confirmation(transport: FakeTelegramTransport) -> None:
    assert len(transport.sent) == 15
    assert "No new cards were needed" in transport.sent[-1][1]
