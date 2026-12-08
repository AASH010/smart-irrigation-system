
import json
import os
import queue
import threading
import time
import uuid
from datetime import datetime, timezone
from pathlib import Path

import paho.mqtt.client as mqtt
from dotenv import load_dotenv
from pydantic import ValidationError

load_dotenv()

from database.database_manager import initialize_database
from database.raw_database_manager import (
    initialize_raw_database,
    save_raw_message,
    update_raw_message_status,
)
from config import mqtt_config
from database.app_database import init_app_database
from models.telemetry import Telemetry
from repositories.telemetry_repository import (
    TelemetryConflictError,
    save_telemetry,
)


from services import event_log, heartbeat
from services import event_types as ET
from services import lineage as lineage_service
from services.telemetry_recovery_service import recovery_worker


BACKEND_DIR = Path(__file__).resolve().parent
STORAGE_DIR = BACKEND_DIR / "storage"

INVALID_DIR = STORAGE_DIR / "invalid"
FAILED_DIR = STORAGE_DIR / "failed"
REPROCESSED_DIR = STORAGE_DIR / "reprocessed"
RAW_DATABASE_DIR = STORAGE_DIR / "raw_databases"

MAX_FILE_SIZE_BYTES = (
    int(os.getenv("INVALID_FILE_MAX_MB", "500")) * 1024 * 1024
)

if MAX_FILE_SIZE_BYTES <= 0:
    raise ValueError("INVALID_FILE_MAX_MB must be greater than zero.")

# One shared definition of the MQTT variables (see config.py).
_MQTT = mqtt_config()
MQTT_BROKER = _MQTT.host
MQTT_PORT = _MQTT.port
MQTT_USERNAME = _MQTT.username
MQTT_PASSWORD = _MQTT.password
MQTT_TOPIC = _MQTT.telemetry_topic
MQTT_CLIENT_ID = os.getenv("MQTT_CLIENT_ID", "nexus-subscriber")

RETRY_DELAY_SECONDS = float(os.getenv("RETRY_DELAY_SECONDS", "5"))

PROCESSING_QUEUE = queue.Queue()
FILE_LOCK = threading.RLock()
QUEUE_LOCK = threading.RLock()
QUEUED_IDS = set()
STOP_EVENT = threading.Event()

# Called with (telemetry_dict, received_ts) after every NEW valid reading.
TELEMETRY_OBSERVERS = []

# Lineage identifiers of the message being processed on this thread; they are
# copied into invalid/ and failed/ JSONL records so later repair or recovery
# outcomes can be linked back to the original MQTT message.
_LINEAGE_CONTEXT = threading.local()

_LAST_BEAT = 0.0
_MESSAGES_SEEN = 0


def utc_now() -> str:
    """Return the current UTC time in ISO-8601 format."""
    return datetime.now(timezone.utc).isoformat()


def ensure_directories():
    """Create all required storage directories."""
    for directory in (
        STORAGE_DIR,
        INVALID_DIR,
        FAILED_DIR,
        REPROCESSED_DIR,
        RAW_DATABASE_DIR,
        STORAGE_DIR / "databases",
    ):
        directory.mkdir(parents=True, exist_ok=True)


def _append_rotating_jsonl(
    directory: Path,
    prefix: str,
    record: dict,
):
    """Append a JSON record to a size-limited JSONL file."""
    directory.mkdir(parents=True, exist_ok=True)

    record = dict(record)
    record.setdefault("record_id", str(uuid.uuid4()))

    encoded_line = (
        json.dumps(
            record,
            ensure_ascii=False,
            allow_nan=False,
            default=str,
        )
        + "\n"
    )
    encoded_bytes = encoded_line.encode("utf-8")

    with FILE_LOCK:
        date_part = datetime.now().strftime("%Y-%m-%d")
        sequence = 1

        while True:
            file_path = directory / (
                f"{prefix}_{date_part}_{sequence:04d}.jsonl"
            )

            if not file_path.exists():
                break

            if (
                file_path.stat().st_size + len(encoded_bytes)
                <= MAX_FILE_SIZE_BYTES
            ):
                break

            sequence += 1

        with file_path.open("ab") as file:
            file.write(encoded_bytes)
            file.flush()
            os.fsync(file.fileno())

    return file_path, encoded_line, record["record_id"]


def _find_record_line_number(file_path: Path, record_id: str):
    """Find a JSONL record's 1-based line number."""
    try:
        with FILE_LOCK:
            with file_path.open("r", encoding="utf-8") as file:
                for line_number, raw_line in enumerate(file, start=1):
                    try:
                        record = json.loads(raw_line)
                    except (json.JSONDecodeError, TypeError):
                        continue

                    if (
                        isinstance(record, dict)
                        and record.get("record_id") == record_id
                    ):
                        return line_number

    except OSError as exc:
        print(f"[INVALID] Could not locate record line number: {exc}")

    return None


def _queue_key(file_path, line_number, raw_line):
    """Create a consistent in-memory key for a recovery task."""
    return (
        f"{Path(file_path).resolve()}:{line_number}:"
        f"{hash(raw_line)}"
    )


def _current_lineage() -> dict:
    """Lineage ids for the message being processed (only non-null values)."""
    context = getattr(_LINEAGE_CONTEXT, "value", None) or {}
    return {key: value for key, value in context.items() if value is not None}


def save_invalid_message(raw_payload, topic: str, reason: str):
    """Persist an invalid message and enqueue it for recovery."""
    record = {
        "received_at": utc_now(),
        "topic": topic,
        "reason": reason,
        "raw_payload": raw_payload,
        **_current_lineage(),
    }

    file_path, stored_line, record_id = _append_rotating_jsonl(
        INVALID_DIR,
        "invalid",
        record,
    )

    line_number = _find_record_line_number(file_path, record_id)

    task = (str(file_path), line_number, stored_line)
    task_key = _queue_key(file_path, line_number, stored_line)

    with QUEUE_LOCK:
        if task_key not in QUEUED_IDS:
            QUEUED_IDS.add(task_key)
            PROCESSING_QUEUE.put(task)

    print(
        f"[INVALID] Stored and queued: {file_path} "
        f"(record_id={record_id}, line={line_number})"
    )
    return file_path


def save_failed_message(raw_payload, topic: str, reason: str):
    """Persist a message that could not be processed."""
    record = {
        "received_at": utc_now(),
        "topic": topic,
        "reason": reason,
        "attempts": 0,
        "raw_payload": raw_payload,
        **_current_lineage(),
    }

    file_path, _, record_id = _append_rotating_jsonl(
        FAILED_DIR,
        "failed",
        record,
    )

    if not file_path.is_file():
        raise OSError(
            f"Failed JSONL file was not created: {file_path}"
        )

    print(f"[FAILED] Stored: {file_path} (record_id={record_id})")
    return file_path


def _store_failed_and_update_raw(
    raw_record_id,
    payload,
    topic,
    reason,
):
    """Persist failed message and update its raw database status."""
    try:
        failed_path = save_failed_message(payload, topic, reason)

    except Exception as storage_exc:
        combined_reason = (
            f"{reason}; failed-file persistence error: "
            f"{type(storage_exc).__name__}: {storage_exc}"
        )

        print(
            "[FAILED] PERSISTENCE ERROR: could not write failed JSONL. "
            f"reason={combined_reason!r}; target_dir={FAILED_DIR}"
        )

        _update_raw_status(
            raw_record_id,
            "valid",
            "failed",
            combined_reason,
        )
        return False

    print(f"[FAILED] File persisted successfully: {failed_path}")

    _update_raw_status(
        raw_record_id,
        "valid",
        "failed",
        reason,
    )
    return True


def _rebuild_queue():
    """Restore pending invalid-message tasks after startup."""
    try:
        from services.invalid_telemetry_processor import (
            iter_pending_records,
        )

        for file_path, line_number, raw_line in iter_pending_records():
            task = (str(file_path), line_number, raw_line)
            task_key = _queue_key(
                file_path,
                line_number,
                raw_line,
            )

            with QUEUE_LOCK:
                if task_key in QUEUED_IDS:
                    continue

                QUEUED_IDS.add(task_key)
                PROCESSING_QUEUE.put(task)

        print("[RECOVERY] Pending invalid-message queue rebuilt.")

    except Exception as exc:
        print(f"[RECOVERY] Could not rebuild queue: {exc}")


def invalid_processor_worker():
    """Process queued invalid-message recovery tasks."""
    from services.invalid_telemetry_processor import (
        process_invalid_record,
    )

    while not STOP_EVENT.is_set():
        try:
            task = PROCESSING_QUEUE.get(timeout=1)

        except queue.Empty:
            continue

        file_path = None
        line_number = None
        raw_line = None
        task_key = None
        retry_task = False

        try:
            if not isinstance(task, (tuple, list)) or len(task) != 3:
                raise ValueError(
                    f"Unexpected recovery task format: {task!r}"
                )

            file_path, line_number, raw_line = task

            task_key = _queue_key(
                file_path,
                line_number,
                raw_line,
            )

            status = process_invalid_record(
                file_path,
                line_number,
                raw_line,
            )

            if status == "retry":
                retry_task = True
                print(
                    "[RECOVERY] Record remains retryable; "
                    f"will retry {Path(file_path).name}:{line_number}"
                )

        except Exception as exc:
            retry_task = True
            print(f"[RECOVERY] Processing error: {exc}")

            if file_path is not None and raw_line is not None:
                task_key = _queue_key(
                    file_path,
                    line_number,
                    raw_line,
                )

        finally:
            with QUEUE_LOCK:
                if task_key is not None:
                    QUEUED_IDS.discard(task_key)

            PROCESSING_QUEUE.task_done()

        if (
            retry_task
            and not STOP_EVENT.is_set()
            and file_path is not None
            and raw_line is not None
        ):
            time.sleep(RETRY_DELAY_SECONDS)

            with QUEUE_LOCK:
                if task_key not in QUEUED_IDS:
                    QUEUED_IDS.add(task_key)
                    PROCESSING_QUEUE.put(
                        (str(file_path), line_number, raw_line)
                    )



def start_invalid_processor():
    """Start invalid-message processing and failed-telemetry recovery."""
    _rebuild_queue()

    invalid_worker = threading.Thread(
        target=invalid_processor_worker,
        name="invalid-telemetry-processor",
        daemon=True,
    )
    invalid_worker.start()

    failed_worker = threading.Thread(
        target=recovery_worker,
        args=(STOP_EVENT, 30),
        name="failed-telemetry-recovery",
        daemon=True,
    )
    failed_worker.start()

    print("[RECOVERY] Invalid-message processor started.")
    print("[RECOVERY] Failed-telemetry recovery worker started.")

    return invalid_worker, failed_worker



def validate_telemetry(payload):
    """Validate the payload using the Telemetry model."""
    if not isinstance(payload, dict):
        return False, "Telemetry payload must be a JSON object."

    try:
        Telemetry.model_validate(payload)
        return True, "Valid telemetry."

    except (ValidationError, ValueError, TypeError) as exc:
        return False, str(exc)


def _update_raw_status(
    record_id,
    validation_status,
    processing_status,
    reason=None,
):
    """Update raw database status without masking pipeline errors."""
    if record_id is None:
        return

    try:
        update_raw_message_status(
            record_id=record_id,
            validation_status=validation_status,
            processing_status=processing_status,
            reason=reason,
        )

    except Exception as exc:
        print(f"[RAW] Could not update record id={record_id}: {exc}")


def _record_conflict(payload, reason: str):
    """Audit a telemetry conflict using the recovery service."""
    from services.telemetry_recovery_service import record_reprocessed

    record_reprocessed(payload, reason)


def on_connect(client, userdata, flags, reason_code, properties):
    """Subscribe to the configured MQTT topic after connecting."""
    if reason_code == 0:
        print(f"[MQTT] Connected to {MQTT_BROKER}:{MQTT_PORT}")
        event_log.record_event(
            ET.MQTT_CONNECTED,
            source_component="subscriber",
            details={"broker": MQTT_BROKER, "port": MQTT_PORT, "topic": MQTT_TOPIC},
        )

        try:
            result = client.subscribe(MQTT_TOPIC, qos=1)

            if result is None:
                print(f"[MQTT] Subscribed to {MQTT_TOPIC}")
                return

            if isinstance(result, tuple):
                subscribe_result = result[0]
            else:
                subscribe_result = result

            if subscribe_result == mqtt.MQTT_ERR_SUCCESS:
                print(f"[MQTT] Subscribed to {MQTT_TOPIC}")
            else:
                print(
                    "[MQTT] Subscription failed: "
                    f"result={subscribe_result}, topic={MQTT_TOPIC}"
                )

        except Exception as exc:
            print(f"[MQTT] Subscription error: {exc}")

    else:
        print(f"[MQTT] Connection failed: {reason_code}")


def on_disconnect(
    client,
    userdata,
    disconnect_flags,
    reason_code,
    properties,
):
    """Log MQTT disconnections."""
    print(f"[MQTT] Disconnected: {reason_code}")
    event_log.record_event(
        ET.MQTT_DISCONNECTED,
        severity="warning",
        source_component="subscriber",
        reason=str(reason_code),
    )


def _beat_subscriber(raw_record_id=None):
    """Throttled heartbeat so /api/health can see the subscriber is alive."""
    global _LAST_BEAT, _MESSAGES_SEEN

    _MESSAGES_SEEN += 1
    now = time.time()

    if now - _LAST_BEAT < 1.0:
        return

    _LAST_BEAT = now
    heartbeat.beat(
        "subscriber",
        "up",
        {"messages_seen": _MESSAGES_SEEN, "last_raw_record_id": raw_record_id},
        now=now,
    )


def _lineage_state(lineage_id, state, reason=None, **kwargs):
    """Record a lineage transition; never let bookkeeping break ingestion."""
    try:
        lineage_service.transition(lineage_id, state, reason=reason, **kwargs)
    except Exception as exc:  # noqa: BLE001
        print(f"[LINEAGE] Could not record {state}: {exc}")


def register_telemetry_observer(observer):
    """Call ``observer(telemetry_dict, received_ts)`` after each new valid reading."""
    if observer not in TELEMETRY_OBSERVERS:
        TELEMETRY_OBSERVERS.append(observer)


def unregister_telemetry_observer(observer):
    if observer in TELEMETRY_OBSERVERS:
        TELEMETRY_OBSERVERS.remove(observer)


def _notify_observers(telemetry):
    received_ts = time.time()

    for observer in list(TELEMETRY_OBSERVERS):
        try:
            observer(telemetry.model_dump(), received_ts)
        except Exception as exc:  # noqa: BLE001
            print(f"[CONTROL] Telemetry observer failed: {type(exc).__name__}: {exc}")


def on_message(client, userdata, message):
    """Archive raw MQTT bytes, then validate and process telemetry."""
    raw_bytes = message.payload
    topic = message.topic
    raw_record_id = None

    # 1. Archive the exact incoming payload.
    try:
        raw_record_id = save_raw_message(
            raw_payload=raw_bytes,
            topic=topic,
        )
        print(f"[RAW] Stored message id={raw_record_id}, topic={topic}")

    except Exception as exc:
        print(f"[RAW] CRITICAL: Could not archive incoming message: {exc}")
        lineage_service.archive_failed(topic, f"{type(exc).__name__}: {exc}")

    # Every message gets an explicit lineage record from this point on.
    lineage_id = lineage_service.begin(raw_record_id, topic)
    _LINEAGE_CONTEXT.value = {
        "raw_record_id": raw_record_id,
        "lineage_id": lineage_id,
    }
    _beat_subscriber(raw_record_id)

    try:
        _process_message(raw_bytes, topic, raw_record_id, lineage_id)
    finally:
        _LINEAGE_CONTEXT.value = {}


def _process_message(raw_bytes, topic, raw_record_id, lineage_id):
    """Decode, parse, validate and store one archived message."""
    ctx = {"raw_record_id": raw_record_id}

    def queue_invalid(stored, reason):
        """Store in invalid/ for repair; returns True when queued."""
        try:
            save_invalid_message(stored, topic, reason)
            _update_raw_status(
                raw_record_id, "invalid", "queued_invalid", reason
            )
            _lineage_state(lineage_id, "QUEUED_FOR_REPAIR", reason, **ctx)
            return True

        except Exception as storage_exc:
            _update_raw_status(raw_record_id, "invalid", "failed", reason)
            _lineage_state(
                lineage_id,
                "FAILED_NEEDS_ATTENTION",
                f"{reason}; could not queue for repair: {storage_exc}",
                **ctx,
            )
            print(f"[INVALID] Could not store message: {storage_exc}")
            return False

    # 2. Decode UTF-8.
    try:
        raw_text = raw_bytes.decode("utf-8")

    except UnicodeDecodeError as exc:
        queue_invalid(
            raw_bytes.decode("utf-8", errors="replace"),
            f"Invalid UTF-8: {exc}",
        )
        return

    # 3. Parse JSON.
    try:
        payload = json.loads(raw_text)

    except (json.JSONDecodeError, ValueError) as exc:
        queue_invalid(raw_text, f"Malformed JSON: {exc}")
        return

    # 4. Validate telemetry structure.
    _lineage_state(lineage_id, "VALIDATING", **ctx)
    is_valid, validation_reason = validate_telemetry(payload)

    if not is_valid:
        queue_invalid(payload, validation_reason)
        return

    # 5. Save valid telemetry.
    try:
        telemetry = Telemetry.model_validate(payload)
        result = save_telemetry(telemetry)
        device_id = getattr(telemetry, "device_id", "unknown")
        timestamp = getattr(telemetry, "timestamp", None)
        ctx.update(device_id=device_id, telemetry_timestamp=timestamp)

        if result == "duplicate":
            _update_raw_status(
                raw_record_id,
                "valid",
                "duplicate",
            )
            _lineage_state(
                lineage_id, "DUPLICATE",
                "Identical telemetry already exists.", **ctx,
            )
            print(
                "[MQTT] Duplicate telemetry ignored: "
                f"device_id={device_id}"
            )

        else:
            _update_raw_status(
                raw_record_id,
                "valid",
                "saved",
            )
            row_id, database_file = lineage_service.lookup_primary_ref(
                device_id, timestamp
            )
            _lineage_state(
                lineage_id, "SAVED_TO_DATASET", None,
                primary_row_id=row_id,
                primary_database_file=database_file,
                **ctx,
            )
            print(
                "[MQTT] Telemetry saved: "
                f"device_id={device_id}"
            )
            _notify_observers(telemetry)

    except TelemetryConflictError as exc:
        reason = str(exc)

        try:
            _record_conflict(payload, reason)
            _update_raw_status(
                raw_record_id,
                "valid",
                "conflict",
                reason,
            )
            _lineage_state(lineage_id, "CONFLICT", reason, **ctx)
            print(f"[CONFLICT] Telemetry conflict audited: {reason}")

        except Exception as audit_exc:
            stored = _store_failed_and_update_raw(
                raw_record_id,
                payload,
                topic,
                f"Conflict audit failed: {audit_exc}",
            )
            _lineage_state(
                lineage_id,
                "FAILED_RETRYING" if stored else "FAILED_NEEDS_ATTENTION",
                f"Conflict audit failed: {audit_exc}",
                **ctx,
            )

    except ValueError as exc:
        queue_invalid(payload, str(exc))

    except (RuntimeError, OSError) as exc:
        reason = f"{type(exc).__name__}: {exc}"
        stored = _store_failed_and_update_raw(
            raw_record_id,
            payload,
            topic,
            reason,
        )
        _lineage_state(
            lineage_id,
            "FAILED_RETRYING" if stored else "FAILED_NEEDS_ATTENTION",
            reason,
            **ctx,
        )

    except Exception as exc:
        reason = f"Unexpected error: {type(exc).__name__}: {exc}"
        stored = _store_failed_and_update_raw(
            raw_record_id,
            payload,
            topic,
            reason,
        )
        _lineage_state(
            lineage_id,
            "FAILED_RETRYING" if stored else "FAILED_NEEDS_ATTENTION",
            reason,
            **ctx,
        )


def _monitor_workers(invalid_worker, failed_worker, lease=None):
    """Publish worker liveness (and keep the ingestion lease alive)."""
    while not STOP_EVENT.is_set():
        if lease is not None:
            lease.renew()

        for name, worker in (
            ("invalid_processor", invalid_worker),
            ("failed_recovery", failed_worker),
        ):
            heartbeat.beat(name, "up" if worker.is_alive() else "down")

        STOP_EVENT.wait(10)


def build_client():
    """Create the MQTT client used for telemetry ingestion."""
    client = mqtt.Client(
        callback_api_version=mqtt.CallbackAPIVersion.VERSION2,
        client_id=MQTT_CLIENT_ID,
    )

    if MQTT_USERNAME:
        client.username_pw_set(MQTT_USERNAME, MQTT_PASSWORD)

    client.on_connect = on_connect
    client.on_disconnect = on_disconnect
    client.on_message = on_message
    return client


def acquire_ingestion_lease():
    """
    Only one process may ingest telemetry. Returns the lease, or None when
    another live process already holds it.
    """
    from services.runtime import Lease

    lease = Lease("ingestion")
    return lease if lease.acquire() else None


def start_ingestion():
    """
    Start ingestion in the background (used when embedded in the API process).

    Returns ``(client, lease)`` or ``None`` when another process is already
    ingesting. Call ``stop_ingestion`` to shut it down.
    """
    ensure_directories()
    initialize_raw_database()
    initialize_database()
    init_app_database()

    lease = acquire_ingestion_lease()

    if lease is None:
        print("[MQTT] Another process is already ingesting telemetry; not starting a second subscriber.")
        return None

    STOP_EVENT.clear()
    invalid_worker, failed_worker = start_invalid_processor()
    threading.Thread(
        target=_monitor_workers,
        args=(invalid_worker, failed_worker, lease),
        name="worker-monitor",
        daemon=True,
    ).start()

    client = build_client()
    client.reconnect_delay_set(min_delay=1, max_delay=30)
    client.connect_async(MQTT_BROKER, MQTT_PORT, keepalive=60)
    client.loop_start()
    return client, lease


def stop_ingestion(started):
    STOP_EVENT.set()
    client, lease = started

    try:
        client.disconnect()
        client.loop_stop()
    except Exception:
        pass

    lease.release()


def main():
    """Initialize databases and start the MQTT subscriber."""
    ensure_directories()
    initialize_raw_database()
    initialize_database()
    init_app_database()

    ingestion_lease = acquire_ingestion_lease()

    if ingestion_lease is None:
        print("[MQTT] Another process is already ingesting telemetry; exiting.")
        return

    invalid_worker, failed_worker = start_invalid_processor()
    threading.Thread(
        target=_monitor_workers,
        args=(invalid_worker, failed_worker, ingestion_lease),
        name="worker-monitor",
        daemon=True,
    ).start()

    # Control plane (pump controller, AUTO/MANUAL engine, watchdog). With
    # AEROSOIL_RUNTIME=disabled this process is ingestion-only.
    from services.runtime import start_control_plane

    control_plane = start_control_plane(register_observer=register_telemetry_observer)

    client = build_client()

    try:
        print(f"[MQTT] Connecting to {MQTT_BROKER}:{MQTT_PORT}...")
        client.connect(
            MQTT_BROKER,
            MQTT_PORT,
            keepalive=60,
        )
        client.loop_forever()

    except KeyboardInterrupt:
        print("\n[MQTT] Shutdown requested.")

    except Exception as exc:
        print(f"[MQTT] Subscriber stopped due to error: {exc}")
        raise

    finally:
        STOP_EVENT.set()

        if control_plane is not None:
            control_plane.stop()

        ingestion_lease.release()

        try:
            client.disconnect()
        except Exception:
            pass

        print("[MQTT] Subscriber stopped.")


if __name__ == "__main__":
    main()
