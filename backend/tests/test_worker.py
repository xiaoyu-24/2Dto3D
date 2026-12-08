import hashlib
import json
import os
import threading
import time
import uuid
from concurrent.futures import ThreadPoolExecutor
from unittest import mock

from sqlalchemy import text

from app import db as db_mod
from app import worker as worker_mod
from app.db import engine, one
from app.ingest import accept_file, create_batch
from app.queue import claim, finish, renew
from app.worker import process


def _set_concurrency_limit(limit: int):
    with engine.begin() as conn:
        conn.execute(
            text(
                """INSERT INTO platform_setting (id, max_concurrent_tasks) VALUES (1, :lim)
                   ON DUPLICATE KEY UPDATE max_concurrent_tasks = VALUES(max_concurrent_tasks)"""
            ),
            {"lim": limit},
        )


def _enqueue_jobs(account, body, count: int):
    with engine.begin() as conn:
        conn.execute(text("""UPDATE task_stage SET ready_at=DATE_ADD(UTC_TIMESTAMP(6), INTERVAL 1 DAY)
            WHERE state='ready'"""))
    batch = create_batch(account["project"], account["id"], uuid.uuid4().hex)
    receipts = []
    for idx in range(count):
        receipts.append(accept_file(batch["id"], account["id"], f"file-{idx}", f"M12-{idx}.pdf", body))
    return receipts


def isolated_job(account, body):
    # Defer jobs created by earlier tests so the global queue tests claim this job only.
    return _enqueue_jobs(account, body, 1)[0]


def test_worker_parses_real_m12_and_saves_checkpoint_atomically(account, m12):
    assert len(m12) == 104504
    assert hashlib.sha256(m12).hexdigest() == "be06c0a72ba49f73275dcbe515893495b8baadfd1a1aa19579603e2be8a92d2c"
    receipt = isolated_job(account, m12)
    stage = claim("real-m12-worker")
    assert stage["id"] == receipt["stage_id"]
    assert process(stage) is True
    with engine.connect() as conn:
        saved = one(conn, """SELECT t.state,q.state AS stage_state,f.body FROM product_task t
            JOIN task_stage q ON q.task_id=t.id JOIN file_bytes f ON f.sha=q.output_sha
            WHERE t.id=:id""", id=receipt["task_id"])
        checkpoint = json.loads(saved["body"])
        assert saved["state"] == "awaiting_read" and saved["stage_state"] == "done"
        assert checkpoint["page_count"] == 1
        assert checkpoint["source_sha256"] == receipt["sha256"]
        assert checkpoint["pages"][0]["media_box"][2] > 0
        assert one(conn, "SELECT id FROM stage_event WHERE stage_id=:id AND kind='completed'", id=stage["id"])


def test_locked_stage_is_skipped_and_expired_owner_cannot_commit(account, m12):
    receipt = isolated_job(account, m12)
    with engine.begin() as locking_connection:
        one(locking_connection, "SELECT id FROM task_stage WHERE id=:id FOR UPDATE", id=receipt["stage_id"])
        assert claim("blocked-worker") is None
    first = claim("first-worker")
    assert first["id"] == receipt["stage_id"]
    assert renew(first) is True
    assert claim("second-worker") is None
    with engine.begin() as conn:
        conn.execute(text("""UPDATE task_stage SET lease_until=DATE_SUB(UTC_TIMESTAMP(6), INTERVAL 1 SECOND)
            WHERE id=:id"""), {"id": first["id"]})
    assert renew(first) is False
    assert finish(first, checkpoint={"page_count": 1}) is False
    second = claim("second-worker")
    assert second["fence"] == first["fence"] + 1
    assert finish(first, checkpoint={"page_count": 1}) is False
    assert process(second) is True
    assert finish(second, checkpoint={"page_count": 1}) is False


def test_parser_failure_is_persisted_and_next_job_can_run(account, m12):
    receipt = isolated_job(account, b"%PDF-broken")
    assert process(claim("parser-worker")) is True
    with engine.connect() as conn:
        failure = one(conn, "SELECT state,error_code,output_sha FROM task_stage WHERE id=:id", id=receipt["stage_id"])
    assert failure["state"] == "failed"
    assert failure["error_code"] == "pdf_parse_failed"
    assert failure["output_sha"] is None
    next_receipt = isolated_job(account, m12)
    stage = claim("parser-worker")
    assert stage["id"] == next_receipt["stage_id"]
    assert process(stage) is True


def test_claim_respects_global_concurrency_limit_and_fifo(account, m12):
    _set_concurrency_limit(3)
    receipts = _enqueue_jobs(account, m12, 5)

    claimed = [claim(f"worker-{i}") for i in range(4)]
    assert [s["id"] for s in claimed[:3]] == [r["stage_id"] for r in receipts[:3]]
    assert claimed[3] is None
    # Directed claim by stage_id is also bounded by global limit
    assert claim("worker-directed", stage_id=receipts[3]["stage_id"]) is None


def test_expired_running_stage_does_not_occupy_slot_and_can_be_reclaimed(account, m12):
    _set_concurrency_limit(1)
    receipts = _enqueue_jobs(account, m12, 2)

    first = claim("worker-a")
    assert first is not None and first["id"] == receipts[0]["stage_id"]
    assert claim("worker-b") is None

    with engine.begin() as conn:
        conn.execute(
            text("UPDATE task_stage SET lease_until=DATE_SUB(UTC_TIMESTAMP(6), INTERVAL 2 SECOND) WHERE id=:id"),
            {"id": first["id"]},
        )

    reclaimed = claim("worker-b")
    assert reclaimed is not None
    assert reclaimed["id"] == first["id"]
    assert reclaimed["fence"] == first["fence"] + 1
    # Reclaimed stage now occupies the single slot again
    assert claim("worker-c") is None


def test_waiting_ready_and_done_stages_do_not_consume_concurrency_slots(account, m12):
    _set_concurrency_limit(1)
    receipts = _enqueue_jobs(account, m12, 4)

    with engine.begin() as conn:
        conn.execute(
            text("UPDATE task_stage SET state='waiting', lease_until=NULL WHERE id=:id"),
            {"id": receipts[0]["stage_id"]},
        )
        conn.execute(
            text("UPDATE task_stage SET state='done', lease_until=NULL WHERE id=:id"),
            {"id": receipts[1]["stage_id"]},
        )
        # receipts[2] and receipts[3] remain ready

    claimed = claim("worker-1")
    assert claimed is not None and claimed["id"] == receipts[2]["stage_id"]
    # Now 1 running stage fills the limit
    assert claim("worker-2") is None


def test_concurrent_claim_threads_cannot_oversubscribe_last_slot(account, m12):
    _set_concurrency_limit(2)
    receipts = _enqueue_jobs(account, m12, 3)

    # Occupy 1 slot first, leaving exactly 1 slot free
    first = claim("worker-0")
    assert first is not None and first["id"] == receipts[0]["stage_id"]

    barrier = threading.Barrier(2)

    def _race_claim(idx: int):
        barrier.wait(timeout=5)
        return claim(f"racer-{idx}")

    with ThreadPoolExecutor(max_workers=2) as pool:
        results = list(pool.map(_race_claim, (1, 2)))

    won = [r for r in results if r is not None]
    assert len(won) == 1
    assert won[0]["id"] == receipts[1]["stage_id"]


def test_missing_platform_setting_row_defaults_to_serial_limit_one(account, m12):
    receipts = _enqueue_jobs(account, m12, 2)
    with engine.begin() as conn:
        conn.execute(text("DELETE FROM platform_setting"))
    try:
        first = claim("worker-1")
        assert first is not None and first["id"] == receipts[0]["stage_id"]
        assert claim("worker-2") is None
    finally:
        _set_concurrency_limit(2)


def test_lowering_limit_does_not_interrupt_running_and_blocks_new_claims_until_below_limit(account, m12):
    _set_concurrency_limit(3)
    receipts = _enqueue_jobs(account, m12, 4)

    running = [claim(f"worker-{i}") for i in range(3)]
    assert all(s is not None for s in running)

    # Lower limit from 3 to 1 while 3 are running
    _set_concurrency_limit(1)

    # All 3 remain running; new claim is blocked
    with engine.connect() as conn:
        running_cnt = conn.execute(
            text("SELECT COUNT(*) FROM task_stage WHERE id IN (:a, :b, :c) AND state='running'"),
            {"a": running[0]["id"], "b": running[1]["id"], "c": running[2]["id"]},
        ).scalar()
    assert int(running_cnt) == 3
    assert claim("worker-4") is None

    # Finish 2 of them -> still 1 running (== limit 1), so 4th cannot be claimed yet
    assert finish(running[0], checkpoint={"page_count": 1}) is True
    assert finish(running[1], checkpoint={"page_count": 1}) is True
    assert claim("worker-4") is None

    # Finish the 3rd -> 0 running (< limit 1), now 4th can be claimed
    assert finish(running[2], checkpoint={"page_count": 1}) is True
    fourth = claim("worker-4")
    assert fourth is not None and fourth["id"] == receipts[3]["stage_id"]


def test_worker_pool_runs_up_to_task_concurrency_limit_in_parallel(monkeypatch):
    # Case 7: TASK_CONCURRENCY_LIMIT=3 -> max simultaneous process() calls == 3
    monkeypatch.setenv("TASK_CONCURRENCY_LIMIT", "3")
    stages = [{"id": i, "task_id": i, "fence": 1} for i in range(1, 6)]
    lock = threading.Lock()
    in_flight = 0
    max_in_flight = 0
    three_running = threading.Event()
    release = threading.Event()
    completed: list[int] = []
    stopped = threading.Event()

    def fake_claim(_owner):
        with lock:
            return stages.pop(0) if stages else None

    def fake_process(stage):
        nonlocal in_flight, max_in_flight
        with lock:
            in_flight += 1
            if in_flight > max_in_flight:
                max_in_flight = in_flight
            if in_flight == 3:
                three_running.set()
        release.wait(timeout=5)
        with lock:
            in_flight -= 1
            completed.append(stage["id"])
            if len(completed) == 5:
                stopped.set()
        return True

    monkeypatch.setattr(worker_mod, "claim", fake_claim)
    monkeypatch.setattr(worker_mod, "process", fake_process)
    monkeypatch.setattr(worker_mod, "health_ping", lambda: None)

    t = threading.Thread(
        target=worker_mod.run_worker_loop,
        args=(stopped,),
        kwargs={"owner": "test-worker", "poll_interval": 0.01, "drain_seconds": 5},
    )
    t.start()
    try:
        assert three_running.wait(timeout=3), "Expected 3 stages running concurrently"
        release.set()
        t.join(timeout=5)
        assert not t.is_alive()
    finally:
        release.set()
        stopped.set()
        t.join(timeout=2)

    assert max_in_flight == 3
    assert sorted(completed) == [1, 2, 3, 4, 5]


def test_worker_pool_defaults_to_serial_when_limit_env_unset(monkeypatch):
    # Case 8: Unset TASK_CONCURRENCY_LIMIT -> max simultaneous process() == 1
    monkeypatch.delenv("TASK_CONCURRENCY_LIMIT", raising=False)
    stages = [{"id": i, "task_id": i, "fence": 1} for i in range(1, 4)]
    lock = threading.Lock()
    in_flight = 0
    max_in_flight = 0
    completed: list[int] = []
    stopped = threading.Event()

    def fake_claim(_owner):
        with lock:
            return stages.pop(0) if stages else None

    def fake_process(stage):
        nonlocal in_flight, max_in_flight
        with lock:
            in_flight += 1
            max_in_flight = max(max_in_flight, in_flight)
        time.sleep(0.05)
        with lock:
            in_flight -= 1
            completed.append(stage["id"])
            if len(completed) == 3:
                stopped.set()
        return True

    monkeypatch.setattr(worker_mod, "claim", fake_claim)
    monkeypatch.setattr(worker_mod, "process", fake_process)
    monkeypatch.setattr(worker_mod, "health_ping", lambda: None)

    worker_mod.run_worker_loop(stopped, owner="serial-worker", poll_interval=0.01, drain_seconds=5)
    assert max_in_flight == 1
    assert completed == [1, 2, 3]


def test_worker_pool_continues_after_process_raises_runtime_error(monkeypatch):
    # Case 9: Single process() raises RuntimeError -> main loop keeps claiming and finishes remaining stages
    monkeypatch.setenv("TASK_CONCURRENCY_LIMIT", "2")
    stages = [{"id": 1, "task_id": 1, "fence": 1}, {"id": 2, "task_id": 2, "fence": 1}]
    lock = threading.Lock()
    seen: list[int] = []
    stopped = threading.Event()

    def fake_claim(_owner):
        with lock:
            return stages.pop(0) if stages else None

    def fake_process(stage):
        with lock:
            seen.append(stage["id"])
        if stage["id"] == 1:
            raise RuntimeError("boom")
        stopped.set()
        return True

    monkeypatch.setattr(worker_mod, "claim", fake_claim)
    monkeypatch.setattr(worker_mod, "process", fake_process)
    monkeypatch.setattr(worker_mod, "health_ping", lambda: None)

    worker_mod.run_worker_loop(stopped, owner="resilient-worker", poll_interval=0.01, drain_seconds=5)
    assert sorted(seen) == [1, 2]


def test_worker_pool_stops_claiming_and_drains_in_flight_on_stop_signal(monkeypatch):
    # Case 10: On stop signal, stop claiming new stages and let in-flight stage finish within drain window
    monkeypatch.setenv("TASK_CONCURRENCY_LIMIT", "2")
    stages = [{"id": 1, "task_id": 1, "fence": 1}, {"id": 2, "task_id": 2, "fence": 1}]
    started = threading.Event()
    finished = threading.Event()
    stopped = threading.Event()
    claimed_ids: list[int] = []

    def fake_claim(_owner):
        if stopped.is_set() or not stages:
            return None
        s = stages.pop(0)
        claimed_ids.append(s["id"])
        # Trigger stop immediately after first stage is claimed so 2nd should not be claimed
        stopped.set()
        return s

    def fake_process(stage):
        started.set()
        time.sleep(0.15)
        finished.set()
        return True

    monkeypatch.setattr(worker_mod, "claim", fake_claim)
    monkeypatch.setattr(worker_mod, "process", fake_process)
    monkeypatch.setattr(worker_mod, "health_ping", lambda: None)

    worker_mod.run_worker_loop(stopped, owner="drain-worker", poll_interval=0.01, drain_seconds=3)
    assert started.is_set()
    assert finished.is_set()
    assert claimed_ids == [1]


def test_db_engine_pool_scales_with_task_concurrency_limit(monkeypatch):
    monkeypatch.setenv("TASK_CONCURRENCY_LIMIT", "4")
    eng = db_mod.make_engine()
    try:
        assert eng.pool.size() == 2 * 4 + 2
        assert eng.pool._max_overflow == 5
    finally:
        eng.dispose()


def test_cad_runner_build_includes_queue_wait_in_http_timeout(monkeypatch):
    from app import dynamic_work

    monkeypatch.setenv("CAD_QUEUE_WAIT_SECONDS", "180")
    captured = {}

    class FakeResponse:
        status_code = 200
        text = '{"ok": true}'

        def json(self):
            return {"ok": True}

    class FakeClient:
        def __init__(self, *, timeout, **_kwargs):
            captured["timeout"] = timeout

        def __enter__(self):
            return self

        def __exit__(self, *args):
            return False

        def post(self, url, json):
            captured["url"] = url
            captured["json"] = json
            return FakeResponse()

    monkeypatch.setattr(dynamic_work.httpx, "Client", FakeClient)
    res = dynamic_work._cad_runner_build("PRODUCT='X'", timeout_seconds=90)
    assert res == {"ok": True}
    assert captured["timeout"].read == 90 + 180 + 20
    assert captured["timeout"].connect == 10.0
