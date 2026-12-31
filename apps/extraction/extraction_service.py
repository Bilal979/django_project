import logging
import threading
import uuid as uuid_mod

from django.db import close_old_connections, transaction

from apps.extraction.data_transformer import transform_deal
from apps.extraction.hubspot_client import HubSpotClient
from apps.jobs.models import TERMINAL_STATES, Deal, Job, transition
from utils.exceptions import (
    ExternalServiceError,
    HubSpotAuthError,
    JobStateError,
)

logger = logging.getLogger(__name__)

DEFAULT_TENANT_ID = "default"
PAGE_LIMIT = 100  # max records per HubSpot page


class ExtractionService:
    """
    Orchestrates a full HubSpot deals extraction for a single Job.

    Usage:
        service = ExtractionService(job_id)
        service.start_async()   # spawns daemon thread, returns immediately
        # or
        service.run_sync()      # runs in the calling thread (for tests)
    """

    def __init__(self, job_id):
        # Accept UUID objects (as passed by the API layer) or their text form.
        self.job_id = str(job_id)
        self._cancel_requested = False  # cooperative cancellation flag

    def request_cancel(self):
        """Signal the run loop to stop after the current page."""
        self._cancel_requested = True

    def start_async(self):
        """Spawn a daemon background thread running self.run()."""
        thread = threading.Thread(
            target=self.run,
            name=f"extraction-{self.job_id}",
            daemon=True,
        )
        thread.start()
        logger.info("Spawned extraction thread for job %s", self.job_id)
        return thread

    def run_sync(self):
        """Run the extraction in the current thread. Primarily for testing."""
        self.run()

    def run(self):
        """
        Main extraction loop.

        1. Load job; pending -> in_progress (resume if already in_progress).
        2. Resume from checkpoint_cursor if set.
        3. Loop: check cancellation (flag + DB status) -> fetch page ->
           transform -> bulk_create deals -> update checkpoint.
        4. On final page: transition -> completed, record count and end_time.
        5. Any exception is routed to _handle_failure, which marks the job
           failed (or cancelled) without ever overwriting a terminal state.
        """
        client = None
        try:
            close_old_connections()
            job = Job.objects.get(id=self.job_id)

            # Lifecycle gating at thread start (Requirement 13.1/13.5):
            # pending -> in_progress, resume in_progress, exit on terminal.
            if job.status == Job.STATUS_PENDING:
                transition(job, Job.STATUS_IN_PROGRESS)
                logger.info("Job %s started extraction", self.job_id)
            elif job.status == Job.STATUS_IN_PROGRESS:
                logger.info(
                    "Job %s resuming in-progress extraction from cursor %s",
                    self.job_id,
                    job.checkpoint_cursor,
                )
            else:
                logger.info(
                    "Job %s is already in terminal state '%s'; nothing to do",
                    self.job_id,
                    job.status,
                )
                return

            client = HubSpotClient(access_token=job.hubspot_access_token)
            after = job.checkpoint_cursor  # resume from checkpoint if present
            total_saved = job.record_count  # pick up count from prior runs

            try:
                while True:
                    # --- Cooperative cancellation check ---
                    if self._cancel_requested:
                        logger.info(
                            "Job %s: cancellation requested, stopping loop",
                            self.job_id,
                        )
                        break

                    # --- External cancellation check (cancel endpoint) ---
                    # Re-read the Job status so a cancellation performed via
                    # the API stops further page fetches (Requirement 5.4).
                    job.refresh_from_db(fields=["status"])
                    if job.status in TERMINAL_STATES:
                        logger.info(
                            "Job %s reached terminal state '%s' outside the "
                            "worker thread; stopping loop without overwriting",
                            self.job_id,
                            job.status,
                        )
                        break

                    page = client.fetch_deals_page(after=after, limit=PAGE_LIMIT)
                    deals_data = [transform_deal(d) for d in page.deals]

                    if deals_data:
                        tenant_id = job._tenant_id or DEFAULT_TENANT_ID
                        deal_objects = [
                            Deal(
                                id=uuid_mod.uuid4(),
                                job=job,
                                _scan_id=str(job.id),
                                _tenant_id=tenant_id,
                                **data,
                            )
                            for data in deals_data
                        ]
                        with transaction.atomic():
                            Deal.objects.bulk_create(deal_objects)
                            total_saved += len(deal_objects)
                            # Update checkpoint and running count atomically
                            job.record_count = total_saved
                            job.checkpoint_cursor = page.after  # None on last page
                            job.save(
                                update_fields=["record_count", "checkpoint_cursor"]
                            )

                        logger.info(
                            "Job %s: saved page of %d deals (cursor=%s, "
                            "next_cursor=%s, total %d)",
                            self.job_id,
                            len(deal_objects),
                            after,
                            page.after,
                            total_saved,
                        )

                    # Final page: no next cursor
                    if page.after is None:
                        break

                    after = page.after

                # --- Loop exited: complete only when still in_progress ---
                if self._cancel_requested:
                    # Cooperative cancellation (request_cancel()): persist the
                    # cancelled state unless a concurrent writer already
                    # terminalized the Job, so the Job never lingers in
                    # in_progress after a requested stop.
                    job.refresh_from_db(fields=["status"])
                    if job.status == Job.STATUS_IN_PROGRESS:
                        try:
                            transition(job, Job.STATUS_CANCELLED)
                            logger.info(
                                "Job %s cancelled by service request",
                                self.job_id,
                            )
                        except JobStateError as exc:
                            logger.warning(
                                "Job %s: could not persist cancelled state "
                                "(%s); leaving status intact",
                                self.job_id, exc.message,
                            )
                    return

                job.refresh_from_db()
                if job.status != Job.STATUS_IN_PROGRESS:
                    # Externally terminalized (e.g. cancelled via API):
                    # never overwrite that status.
                    logger.info(
                        "Job %s is '%s' at loop exit; leaving status intact",
                        self.job_id,
                        job.status,
                    )
                else:
                    job.record_count = total_saved
                    job.checkpoint_cursor = None
                    # transition() stamps end_time and refuses to
                    # overwrite a terminal state.
                    transition(job, Job.STATUS_COMPLETED)
                    job.save(update_fields=["record_count", "checkpoint_cursor"])
                    logger.info(
                        "Job %s completed with %d records",
                        self.job_id,
                        total_saved,
                    )

            finally:
                if client is not None:
                    client.close()

        except Exception as exc:  # noqa: BLE001 - failure handling lives in 6.2
            self._handle_failure(exc)
        finally:
            # Django ties DB connections to threads; always release them so
            # the daemon thread never leaks a connection (Requirement 17.3).
            close_old_connections()

    def _handle_failure(self, exc: Exception):
        """
        Handle any exception that escapes the run loop.

        - If job is already in a terminal state (completed/failed/cancelled),
          do nothing.
        - If cancellation was requested (self._cancel_requested), transition
          to cancelled.
        - Otherwise transition to failed with an appropriate error message.
        - Always logs at ERROR level with the job id.
        """
        try:
            close_old_connections()
            job = Job.objects.get(id=self.job_id)

            if job.status in TERMINAL_STATES:
                # Already terminal (e.g. concurrently cancelled via API),
                # leave it alone.
                logger.info(
                    "Job %s already in terminal state '%s', not overwriting failure",
                    self.job_id, job.status
                )
                return

            if self._cancel_requested and job.status == Job.STATUS_CANCELLED:
                # Cancellation was already written by the API view — nothing
                # to do.
                logger.info("Job %s already marked cancelled", self.job_id)
                return

            if self._cancel_requested:
                # Cancellation requested but not yet persisted — write it now.
                try:
                    transition(job, Job.STATUS_CANCELLED)
                    logger.info("Job %s cancelled by request", self.job_id)
                except JobStateError:
                    logger.warning(
                        "Job %s: could not transition to cancelled (current status: %s)",
                        self.job_id, job.status
                    )
                return

            # Otherwise: genuine failure
            if isinstance(exc, HubSpotAuthError):
                error_msg = (
                    f"Invalid or expired HubSpot access token. "
                    f"Please verify your token has crm.objects.deals.read scope. "
                    f"Detail: {exc.message}"
                )
            elif isinstance(exc, ExternalServiceError):
                status_detail = f" (HTTP {exc.status_code})" if exc.status_code else ""
                error_msg = f"HubSpot API error{status_detail}: {exc.message}"
            elif isinstance(exc, JobStateError):
                error_msg = f"Job state error: {exc.message}"
            else:
                error_msg = f"Unexpected error during extraction: {exc}"

            try:
                # Persist the failure through the lifecycle helper so the
                # conditional UPDATE cannot overwrite a concurrently written
                # terminal status (e.g. a cancel that raced this failure).
                job.error_message = error_msg[:2000]  # guard long messages
                transition(job, Job.STATUS_FAILED)
                job.save(update_fields=["error_message"])
                logger.error(
                    "Job %s failed: %s", self.job_id, error_msg, exc_info=True
                )
            except JobStateError as race_exc:
                logger.warning(
                    "Job %s: failure state not persisted because the status "
                    "changed concurrently (%s); leaving status intact",
                    self.job_id, race_exc.message,
                )
            except Exception as save_error:  # noqa: BLE001
                logger.error(
                    "Job %s: could not persist failure state: %s",
                    self.job_id, save_error, exc_info=True
                )

        except Job.DoesNotExist:
            logger.error("Job %s not found when handling failure", self.job_id)
        except Exception as outer:  # noqa: BLE001
            logger.error(
                "Job %s: unexpected error in _handle_failure: %s",
                self.job_id, outer, exc_info=True
            )
