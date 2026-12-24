"""Persistent background worker processing jobs with retries, backoff, DLQ, and reservation expiry."""

from __future__ import annotations

import argparse
import logging
import threading
import time

from app.config import get_settings
from app.database import get_engine, get_session_factory
from app.models.base import Base
from app.services.job_service import process_next_job
from app.services.reservation_service import expire_due_reservations

logger = logging.getLogger(__name__)


class BackgroundJobWorker:
    """Stoppable daemon worker that executes persisted jobs and reservation expiry sweeps."""

    def __init__(
        self,
        *,
        poll_interval_seconds: float | None = None,
        expiry_interval_seconds: float | None = None,
    ) -> None:
        settings = get_settings()
        self.poll_interval = (
            settings.job_worker_poll_interval_seconds
            if poll_interval_seconds is None
            else poll_interval_seconds
        )
        self.expiry_interval = (
            settings.job_expiry_sweep_interval_seconds
            if expiry_interval_seconds is None
            else expiry_interval_seconds
        )
        self._stop_event = threading.Event()
        self._thread: threading.Thread | None = None
        self._last_expiry_sweep: float = 0.0

    @property
    def is_running(self) -> bool:
        return self._thread is not None and self._thread.is_alive()

    def run_once(self) -> dict[str, int]:
        """Process all immediately eligible jobs and run an expiry check."""
        processed = 0
        factory = get_session_factory()
        while True:
            db = factory()
            try:
                job = process_next_job(db)
            finally:
                db.close()
            if job is None:
                break
            processed += 1

        db = factory()
        try:
            expiry_summary = expire_due_reservations(db)
        finally:
            db.close()

        return {
            "jobs_processed": processed,
            "reservations_expired": expiry_summary["expired"],
            "released_units": expiry_summary["released_units"],
        }

    def _loop(self) -> None:
        logger.info(
            "BackgroundJobWorker started (poll=%.2fs, expiry_sweep=%.2fs)",
            self.poll_interval,
            self.expiry_interval,
        )
        factory = get_session_factory()
        while not self._stop_event.is_set():
            did_work = False
            try:
                db = factory()
                try:
                    job = process_next_job(db)
                    did_work = job is not None
                finally:
                    db.close()
            except Exception:
                logger.exception("Unexpected error processing background job")

            now_mono = time.monotonic()
            if (now_mono - self._last_expiry_sweep) >= self.expiry_interval:
                self._last_expiry_sweep = now_mono
                try:
                    db = factory()
                    try:
                        summary = expire_due_reservations(db)
                        if summary["expired"] > 0:
                            logger.info("Expiry sweep released %d unit(s) across %d reservation(s)", summary["released_units"], summary["expired"])
                    finally:
                        db.close()
                except Exception:
                    logger.exception("Unexpected error during reservation expiry sweep")

            if not did_work:
                self._stop_event.wait(self.poll_interval)
        logger.info("BackgroundJobWorker stopped")

    def start(self) -> None:
        if self.is_running:
            return
        self._stop_event.clear()
        self._thread = threading.Thread(
            target=self._loop,
            name="background-job-worker",
            daemon=True,
        )
        self._thread.start()

    def stop(self, timeout: float = 5.0) -> None:
        self._stop_event.set()
        if self._thread is not None:
            self._thread.join(timeout=timeout)
            self._thread = None


worker_instance = BackgroundJobWorker()


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description="Run the persistent background job & expiry worker.")
    parser.add_argument("--once", action="store_true", help="Process due jobs once and exit.")
    parser.add_argument("--interval", type=float, default=None, help="Polling interval in seconds.")
    parser.add_argument("--log-level", default=get_settings().log_level, help="Logging level.")
    args = parser.parse_args(argv)

    logging.basicConfig(
        level=getattr(logging, args.log_level.upper(), logging.INFO),
        format="%(asctime)s %(levelname)s [%(name)s] %(message)s",
    )

    # Ensure schema exists if running standalone before API startup.
    Base.metadata.create_all(bind=get_engine())

    runner = BackgroundJobWorker(poll_interval_seconds=args.interval)
    if args.once:
        summary = runner.run_once()
        logger.info("Single worker pass complete: %s", summary)
        return 0

    runner.start()
    try:
        while True:
            threading.Event().wait(1.0)
    except KeyboardInterrupt:
        logger.info("Shutting down background job worker...")
        runner.stop()
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
