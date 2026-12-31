import uuid

from django.db import models
from django.utils import timezone


class Job(models.Model):
    """One HubSpot deals extraction run (table ``hubspot_jobs``)."""

    STATUS_PENDING = "pending"
    STATUS_IN_PROGRESS = "in_progress"
    STATUS_COMPLETED = "completed"
    STATUS_FAILED = "failed"
    STATUS_CANCELLED = "cancelled"

    STATUS_CHOICES = [
        (STATUS_PENDING, "Pending"),
        (STATUS_IN_PROGRESS, "In progress"),
        (STATUS_COMPLETED, "Completed"),
        (STATUS_FAILED, "Failed"),
        (STATUS_CANCELLED, "Cancelled"),
    ]

    id = models.UUIDField(primary_key=True, default=uuid.uuid4, editable=False)
    hubspot_access_token = models.CharField(max_length=500)
    status = models.CharField(
        max_length=20,
        choices=STATUS_CHOICES,
        default=STATUS_PENDING,
    )
    start_time = models.DateTimeField(auto_now_add=True)
    end_time = models.DateTimeField(null=True, blank=True)
    record_count = models.IntegerField(default=0)
    error_message = models.TextField(null=True, blank=True)
    checkpoint_cursor = models.CharField(max_length=500, null=True, blank=True)
    _tenant_id = models.CharField(max_length=100, default="default")

    class Meta:
        db_table = "hubspot_jobs"
        indexes = [
            models.Index(fields=["status"]),
            models.Index(fields=["start_time"]),
        ]

    def __str__(self) -> str:
        return f"Job {self.id} [{self.status}]"


class Deal(models.Model):
    """One HubSpot deal row extracted by a Job (table ``hubspot_deals``)."""

    id = models.UUIDField(primary_key=True, default=uuid.uuid4, editable=False)
    job = models.ForeignKey("Job", on_delete=models.CASCADE, related_name="deals")
    hubspot_deal_id = models.CharField(max_length=100)
    dealname = models.CharField(max_length=500, null=True, blank=True)
    amount = models.DecimalField(max_digits=20, decimal_places=2, null=True, blank=True)
    dealstage = models.CharField(max_length=200, null=True, blank=True)
    closedate = models.DateField(null=True, blank=True)
    createdate = models.DateTimeField(null=True, blank=True)
    hubspot_owner_id = models.CharField(max_length=100, null=True, blank=True)
    pipeline = models.CharField(max_length=200, null=True, blank=True)
    raw_properties = models.JSONField()
    _extracted_at = models.DateTimeField(auto_now_add=True)
    _scan_id = models.CharField(max_length=100)
    _tenant_id = models.CharField(max_length=100, default="default")

    class Meta:
        db_table = "hubspot_deals"
        indexes = [
            models.Index(fields=["job"]),
            models.Index(fields=["hubspot_deal_id"]),
            models.Index(fields=["_scan_id"]),
        ]

    def __str__(self) -> str:
        return f"Deal {self.hubspot_deal_id} (job {self._scan_id})"


# ---------------------------------------------------------------------------
# Job lifecycle enforcement (Job_Manager).
#
# States: pending -> in_progress -> {completed | failed | cancelled}, with a
# direct pending -> cancelled move for cancellations that race the worker
# thread start. Terminal states never transition again.
# ---------------------------------------------------------------------------

TERMINAL_STATES = {Job.STATUS_COMPLETED, Job.STATUS_FAILED, Job.STATUS_CANCELLED}

VALID_TRANSITIONS = {
    Job.STATUS_PENDING: {Job.STATUS_IN_PROGRESS, Job.STATUS_CANCELLED},
    Job.STATUS_IN_PROGRESS: {Job.STATUS_COMPLETED, Job.STATUS_FAILED, Job.STATUS_CANCELLED},
    Job.STATUS_COMPLETED: set(),
    Job.STATUS_FAILED: set(),
    Job.STATUS_CANCELLED: set(),
}


def transition(job, new_status):
    """Move ``job`` to ``new_status`` enforcing the lifecycle state machine.

    Raises ``utils.exceptions.JobStateError`` when ``new_status`` is not a
    valid target for the Job's current status, or when a concurrent writer
    already changed the row's status (so terminal states can never be
    overwritten by a racing thread). The update is applied as a single
    conditional ``UPDATE`` scoped to the Job's current status; terminal
    targets also stamp ``end_time`` with the current time. The updated Job
    is returned with its in-memory attributes kept in sync.

    The exception module is imported lazily inside the function body to avoid
    circular imports between apps.jobs.models and utils.exceptions.
    """
    from utils.exceptions import JobStateError

    allowed = VALID_TRANSITIONS.get(job.status, set())
    if new_status not in allowed:
        raise JobStateError(
            f"Invalid status transition for job {job.id}: "
            f"{job.status!r} -> {new_status!r}"
        )

    update_kwargs = {"status": new_status}
    if new_status in TERMINAL_STATES:
        end_time = timezone.now()
        update_kwargs["end_time"] = end_time
    else:
        end_time = job.end_time

    updated = type(job).objects.filter(
        id=job.id, status=job.status
    ).update(**update_kwargs)
    if not updated:
        raise JobStateError(
            f"Concurrent status change for job {job.id}; "
            f"expected {job.status!r} but the row was modified by another writer."
        )

    job.status = new_status
    job.end_time = end_time
    return job
