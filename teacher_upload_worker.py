"""Background worker for queued teacher upload ingestion and problem authoring."""

from __future__ import annotations

import asyncio
import logging
import os
import socket
import time
import uuid

from config.settings import (
    apollo_stages_authoring_course_ids,
    apollo_stages_authoring_enabled_for_course,
)
from knowledge.teacher_weekly import TeacherWeeklyStorage

log = logging.getLogger("teacher_upload_worker")
logging.basicConfig(level=logging.INFO, format="%(asctime)s %(levelname)s %(message)s")


def main() -> None:
    storage = TeacherWeeklyStorage()
    if any(
        apollo_stages_authoring_enabled_for_course(course_id)
        for course_id in apollo_stages_authoring_course_ids()
    ):
        _run_uploads_and_authoring(storage)
    else:
        storage.run_upload_worker_loop()


def _run_uploads_and_authoring(storage: TeacherWeeklyStorage) -> None:
    """One upload job, then one authoring job; a failure of either is only logged."""
    # Imported here so that a worker with authoring off loads no Apollo code.
    from apollo.stages.authoring.worker import job_time_limit, process_next_authoring_job
    from database.session import run_async

    worker_id = f"{socket.gethostname()}:{os.getpid()}:{uuid.uuid4().hex[:8]}"
    log.info("Teacher upload and authoring worker started as %s", worker_id)
    while True:
        uploaded = authored = False
        try:
            uploaded = storage.process_next_upload_job(lease_owner=worker_id)
        except Exception:
            log.exception("Teacher upload worker iteration failed")
        try:
            authored = run_async(
                asyncio.wait_for(
                    process_next_authoring_job(lease_owner=worker_id), job_time_limit()
                )
            )
        except Exception:
            log.exception("Authoring worker iteration failed")
        if not (uploaded or authored):
            time.sleep(storage.job_poll_seconds)


if __name__ == "__main__":  # pragma: no cover - manual entrypoint
    main()
