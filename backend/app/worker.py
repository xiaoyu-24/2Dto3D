import logging
import os
import subprocess
import signal
import socket
import threading
import uuid
from concurrent.futures import Future, ThreadPoolExecutor, wait
from pathlib import Path

from sqlalchemy.exc import SQLAlchemyError

from app.db import engine, one, task_concurrency_limit
from app.dynamic_work import fail_dynamic_stage, run_dynamic_stage
from app.m1_read import read_stage, save_read
from app.m2_work import fail_stage, run_stage as run_m2
from app.m3_models import Deferred, defer
from app.pdf import extract_pdf
from app.queue import claim, finish, renew

logger = logging.getLogger("worker")


def _worker_drain_seconds(default: float = 60.0) -> float:
    raw = os.environ.get("WORKER_DRAIN_SECONDS")
    if raw is None or not str(raw).strip():
        return default
    try:
        return max(0.0, float(str(raw).strip()))
    except ValueError:
        return default


def health_ping():
    if path := os.environ.get("WORKER_HEARTBEAT"):
        Path(path).touch()


def process(stage):
    stopped = threading.Event()

    def heartbeat():
        while not stopped.wait(20):
            try:
                health_ping()
                if not renew(stage):
                    return
            except SQLAlchemyError:
                logger.warning("Lease renewal failed for stage=%s task=%s", stage["id"], stage["task_id"])
                return

    thread = threading.Thread(target=heartbeat, daemon=True)
    thread.start()
    try:
        if stage["stage_name"] == "dynamic_convert":
            try:
                return run_dynamic_stage(stage)
            except Exception as error:
                logger.warning("Dynamic stage=%s task=%s failed: %s", stage["id"], stage["task_id"], str(error)[:300])
                return fail_dynamic_stage(stage, str(error)[:1000])
        if stage["stage_name"] in ("m2_read", "m2_prepare"):
            try:
                return run_m2(stage)
            except Deferred as failure:
                return defer(stage, failure)
            except (ValueError, KeyError, TypeError, OSError, subprocess.SubprocessError) as error:
                logger.warning("M2 stage=%s task=%s failed: %s", stage["id"], stage["task_id"], str(error)[:300])
                return fail_stage(stage, str(error)[:1000])
        if stage["stage_name"] == "vision_read":
            try:
                return read_stage(stage)
            except Deferred as failure:
                return defer(stage, failure)
            except (ValueError, subprocess.SubprocessError) as error:
                logger.warning("Evidence preparation failed for stage=%s task=%s: %s", stage["id"], stage["task_id"], type(error).__name__)
                return save_read(stage, {}, "read_pending", "原图指纹、解析检查点或页图渲染校验失败")
        with engine.connect() as conn:
            source = one(conn, "SELECT body FROM file_bytes WHERE sha=:sha", sha=stage["input_sha"])
        try:
            checkpoint = extract_pdf(source["body"])
        except Exception as error:
            logger.warning("PDF parsing failed for stage=%s task=%s: %s", stage["id"], stage["task_id"], type(error).__name__)
            return finish(stage, error=f"无法解析 PDF（{type(error).__name__}），请检查原文件")
        return finish(stage, checkpoint=checkpoint)
    finally:
        stopped.set()
        thread.join()


def _run_safely(stage):
    try:
        committed = process(stage)
        logger.info("Finished stage=%s task=%s committed=%s", stage["id"], stage["task_id"], committed)
        return committed
    except Exception:
        logger.exception("Unhandled error while processing stage=%s task=%s", stage["id"], stage["task_id"])
        return False


def run_worker_loop(
    stopped: threading.Event,
    *,
    owner: str | None = None,
    limit: int | None = None,
    drain_seconds: float | None = None,
    poll_interval: float = 1.0,
):
    worker_owner = owner or f"{socket.gethostname()}:{uuid.uuid4()}"
    worker_limit = task_concurrency_limit() if limit is None else max(1, min(16, int(limit)))
    drain = _worker_drain_seconds() if drain_seconds is None else max(0.0, float(drain_seconds))
    logger.info("Worker started: %s (concurrency_limit=%d, drain_seconds=%.0f)", worker_owner, worker_limit, drain)

    executor = ThreadPoolExecutor(max_workers=worker_limit, thread_name_prefix="stage")
    active: set[Future] = set()
    try:
        while not stopped.is_set():
            active = {f for f in active if not f.done()}
            try:
                health_ping()
            except OSError:
                logger.warning("Worker heartbeat touch failed")
            if len(active) < worker_limit:
                try:
                    stage = claim(worker_owner)
                except SQLAlchemyError:
                    logger.warning("Database operation failed; work remains recoverable by lease expiry")
                    stage = None
                if stage:
                    logger.info("Claimed stage=%s task=%s fence=%s", stage["id"], stage["task_id"], stage["fence"])
                    active.add(executor.submit(_run_safely, stage))
                    continue
            stopped.wait(poll_interval)
    finally:
        pending = {f for f in active if not f.done()}
        if pending:
            logger.info("Draining %d active stage(s) for up to %.1fs", len(pending), drain)
            _, not_done = wait(pending, timeout=drain)
            if not_done:
                logger.warning("Drain timeout reached with %d stage(s) still running", len(not_done))
        executor.shutdown(wait=False, cancel_futures=True)


def main():
    logging.basicConfig(level=logging.INFO, format="%(asctime)s %(levelname)s [%(threadName)s] %(message)s")
    stopped = threading.Event()
    for sig in (signal.SIGTERM, signal.SIGINT):
        signal.signal(sig, lambda *_: stopped.set())
    run_worker_loop(stopped)


if __name__ == "__main__":
    main()
