"""
Seed data factories for the HubSpot Deals ETL test suite.

All factories create in-memory or DB objects with deterministic values.
No network calls are made.
"""
import random
import uuid
from datetime import datetime, timezone, timedelta

from apps.jobs.models import Job, Deal

# ---------------------------------------------------------------------------
# Fixed UUIDs for deterministic testing
# ---------------------------------------------------------------------------
JOB_IDS = {
    'pending':     uuid.UUID('00000000-0000-0000-0000-000000000001'),
    'in_progress': uuid.UUID('00000000-0000-0000-0000-000000000002'),
    'completed':   uuid.UUID('00000000-0000-0000-0000-000000000003'),
    'failed':      uuid.UUID('00000000-0000-0000-0000-000000000004'),
    'cancelled':   uuid.UUID('00000000-0000-0000-0000-000000000005'),
    'zero_deals':  uuid.UUID('00000000-0000-0000-0000-000000000006'),
}

# ---------------------------------------------------------------------------
# Five representative HubSpot deal payloads (raw API response format)
# ---------------------------------------------------------------------------
MOCK_HUBSPOT_DEALS = [
    {
        "id": "101",
        "properties": {
            "dealname": "Deal Alpha",
            "amount": "5000.00",
            "dealstage": "qualified",
            "closedate": "2024-03-15",
            "createdate": "2024-01-10T08:00:00.000Z",
            "hubspot_owner_id": "owner_1",
            "pipeline": "default",
        },
    },
    {
        "id": "102",
        "properties": {
            "dealname": "Deal Beta",
            "amount": "25000.00",
            "dealstage": "presentationscheduled",
            "closedate": "2024-04-20",
            "createdate": "2024-01-15T09:30:00.000Z",
            "hubspot_owner_id": "owner_2",
            "pipeline": "default",
        },
    },
    {
        "id": "103",
        "properties": {
            "dealname": "Deal Gamma",
            "amount": "50000.00",
            "dealstage": "closedwon",
            "closedate": "2024-02-28",
            "createdate": "2024-01-20T10:00:00.000Z",
            "hubspot_owner_id": "owner_1",
            "pipeline": "enterprise",
        },
    },
    {
        "id": "104",
        "properties": {
            "dealname": "Deal Delta",
            "amount": "75000.00",
            "dealstage": "closedlost",
            "closedate": "2024-03-01",
            "createdate": "2024-01-25T11:00:00.000Z",
            "hubspot_owner_id": "owner_3",
            "pipeline": "enterprise",
        },
    },
    {
        "id": "105",
        "properties": {
            "dealname": "Deal Epsilon",
            "amount": "100000.00",
            "dealstage": "closedwon",
            "closedate": "2024-05-30",
            "createdate": "2024-02-01T12:00:00.000Z",
            "hubspot_owner_id": "owner_2",
            "pipeline": "default",
        },
    },
]


# ---------------------------------------------------------------------------
# Base timestamps
# ---------------------------------------------------------------------------
BASE_START = datetime(2024, 1, 1, 10, 0, 0, tzinfo=timezone.utc)
BASE_END = datetime(2024, 1, 1, 10, 5, 0, tzinfo=timezone.utc)  # 5 min later


# ---------------------------------------------------------------------------
# Job factories
# ---------------------------------------------------------------------------

def make_pending_job(save=True) -> Job:
    job = Job(
        id=JOB_IDS['pending'],
        hubspot_access_token='token_pending',
        status=Job.STATUS_PENDING,
    )
    if save:
        job.save()
    return job


def make_in_progress_job(save=True) -> Job:
    job = Job(
        id=JOB_IDS['in_progress'],
        hubspot_access_token='token_in_progress',
        status=Job.STATUS_IN_PROGRESS,
        checkpoint_cursor='cursor_page_2',
        record_count=50,
    )
    if save:
        job.save()
    return job


def make_completed_job(save=True) -> Job:
    """Completed job with 5 associated deal records."""
    job = Job(
        id=JOB_IDS['completed'],
        hubspot_access_token='token_completed',
        status=Job.STATUS_COMPLETED,
        record_count=5,
        end_time=BASE_END,
    )
    if save:
        job.save()
    return job


def make_failed_job(save=True) -> Job:
    job = Job(
        id=JOB_IDS['failed'],
        hubspot_access_token='token_bad',
        status=Job.STATUS_FAILED,
        record_count=0,
        end_time=BASE_END,
        error_message='Invalid or expired HubSpot access token.',
    )
    if save:
        job.save()
    return job


def make_cancelled_job(save=True) -> Job:
    job = Job(
        id=JOB_IDS['cancelled'],
        hubspot_access_token='token_cancelled',
        status=Job.STATUS_CANCELLED,
        record_count=10,
        end_time=BASE_END,
        checkpoint_cursor='cursor_stopped',
    )
    if save:
        job.save()
    return job


def make_zero_deals_job(save=True) -> Job:
    """Completed job with zero deal records."""
    job = Job(
        id=JOB_IDS['zero_deals'],
        hubspot_access_token='token_zero',
        status=Job.STATUS_COMPLETED,
        record_count=0,
        end_time=BASE_END,
    )
    if save:
        job.save()
    return job


# ---------------------------------------------------------------------------
# Deal factory
# ---------------------------------------------------------------------------

def make_deals_for_job(job: Job, save=True) -> list:
    """
    Create 5 Deal records for the given job, using MOCK_HUBSPOT_DEALS as the source.
    Returns the list of Deal instances.
    """
    from apps.extraction.data_transformer import transform_deal

    deals = []
    for payload in MOCK_HUBSPOT_DEALS:
        data = transform_deal(payload)
        deal = Deal(
            id=uuid.uuid4(),
            job=job,
            _scan_id=str(job.id),
            _tenant_id=job._tenant_id or 'default',
            **data,
        )
        deals.append(deal)

    if save:
        Deal.objects.bulk_create(deals)

    return deals


# ---------------------------------------------------------------------------
# Full seed: create all jobs and deals
# ---------------------------------------------------------------------------

def seed_all():
    """
    Create all seeded jobs in the database.
    Returns a dict of {status_key: job_instance}.
    """
    jobs = {}
    jobs['pending'] = make_pending_job()
    jobs['in_progress'] = make_in_progress_job()
    jobs['completed'] = make_completed_job()
    jobs['failed'] = make_failed_job()
    jobs['cancelled'] = make_cancelled_job()
    jobs['zero_deals'] = make_zero_deals_job()

    # Create 5 deals for the completed job
    make_deals_for_job(jobs['completed'])

    return jobs


# ---------------------------------------------------------------------------
# Timestamp pinning
#
# Job.start_time is auto_now_add, so it is always stamped with the wall clock
# at save time. These helpers pin deterministic start/end timestamps on
# saved rows so that ordering and duration assertions in the seeded and
# property suites are stable.
# ---------------------------------------------------------------------------

def set_start_time(job: Job, value: datetime) -> Job:
    """Pin a saved Job's start_time to ``value`` (queryset-level update)."""
    Job.objects.filter(id=job.id).update(start_time=value)
    job.start_time = value
    return job


def set_end_time(job: Job, value: datetime) -> Job:
    """Pin a saved Job's end_time to ``value`` (queryset-level update)."""
    Job.objects.filter(id=job.id).update(end_time=value)
    job.end_time = value
    return job


def seed_deterministic_timestamps(jobs: dict = None) -> dict:
    """
    Give every seeded job the fixed BASE_START..BASE_END window (5 minutes)
    so `-start_time` ordering and average-duration statistics are exact.
    Jobs created later receive later starts, preserving creation order.

    ``jobs`` may be omitted, in which case every Job row currently stored
    (e.g. everything created by ``seed_all()``) is pinned deterministically.
    """
    if jobs is None:
        jobs = {str(job.id): job for job in Job.objects.all()}
    for offset, (key, job) in enumerate(sorted(jobs.items())):
        start = BASE_START + timedelta(minutes=offset)
        set_start_time(job, start)
        if job.end_time is not None:
            set_end_time(job, start + (BASE_END - BASE_START))
    return jobs


# ---------------------------------------------------------------------------
# Randomized factories backing the hypothesis property generators
# (Properties 2, 3, 5, 6, 16): arbitrary states, timestamps, cursors,
# token strings, and deal payloads.
# ---------------------------------------------------------------------------

ALL_STATUSES = [
    Job.STATUS_PENDING,
    Job.STATUS_IN_PROGRESS,
    Job.STATUS_COMPLETED,
    Job.STATUS_FAILED,
    Job.STATUS_CANCELLED,
]

TOKEN_ALPHABET = "abcdefghijklmnopqrstuvwxyzABCDEFGHIJKLMNOPQRSTUVWXYZ0123456789-_."


def make_random_job(
    status=None,
    start_time=None,
    end_time=None,
    checkpoint_cursor=None,
    error_message=None,
    record_count=None,
    token=None,
    save=True,
) -> Job:
    """
    Build a Job with caller-supplied or randomly generated field values.

    Any argument left as None is randomized: status from the five valid
    states, token from TOKEN_ALPHABET, record_count in [0, 500], cursor
    and error text from small alphabets. Timestamps default to a window
    around BASE_START with a positive end-start duration when terminal.
    """
    rng = random.Random()

    if status is None:
        status = rng.choice(ALL_STATUSES)
    if token is None:
        token = "tok_" + "".join(rng.choices(TOKEN_ALPHABET, k=rng.randint(1, 24)))
    if record_count is None:
        record_count = rng.randint(0, 500)
    if checkpoint_cursor is None and status in (
        Job.STATUS_IN_PROGRESS,
        Job.STATUS_CANCELLED,
    ):
        checkpoint_cursor = "cursor_" + "".join(rng.choices("0123456789", k=4))
    if error_message is None and status == Job.STATUS_FAILED:
        error_message = "Random failure: " + "".join(rng.choices(TOKEN_ALPHABET, k=12))
    if start_time is None:
        start_time = BASE_START + timedelta(seconds=rng.randint(0, 3600))
    if end_time is None and status in (Job.STATUS_COMPLETED, Job.STATUS_FAILED, Job.STATUS_CANCELLED):
        end_time = start_time + timedelta(seconds=rng.randint(1, 1800))

    job = Job(
        id=uuid.uuid4(),
        hubspot_access_token=token,
        status=status,
        checkpoint_cursor=checkpoint_cursor,
        record_count=record_count,
        error_message=error_message,
        _tenant_id="default",
    )
    if save:
        job.save()
        set_start_time(job, start_time)
        if end_time is not None:
            set_end_time(job, end_time)
        else:
            job.end_time = None
    else:
        job.start_time = start_time
        job.end_time = end_time
    return job


def make_random_deal_payload(
    deal_id=None,
    include_properties=None,
) -> dict:
    """
    Build one raw HubSpot deal payload with randomized property values.

    ``include_properties`` may restrict the seven requested property names;
    the default generates all seven with a mix of well-formed values.
    """
    from apps.extraction.data_transformer import DEAL_PROPERTY_FIELDS

    rng = random.Random()
    if deal_id is None:
        deal_id = str(rng.randint(1, 10**9))
    names = list(include_properties) if include_properties is not None else list(DEAL_PROPERTY_FIELDS)

    properties = {}
    for name in names:
        if name == "amount":
            properties[name] = f"{rng.randint(0, 10**7)}.{rng.randint(0, 99):02d}"
        elif name == "closedate":
            properties[name] = f"2024-{rng.randint(1, 12):02d}-{rng.randint(1, 28):02d}"
        elif name == "createdate":
            properties[name] = (
                f"2024-{rng.randint(1, 12):02d}-{rng.randint(1, 28):02d}"
                f"T{rng.randint(0, 23):02d}:{rng.randint(0, 59):02d}:00.000Z"
            )
        else:
            properties[name] = "".join(rng.choices(TOKEN_ALPHABET, k=rng.randint(1, 16)))
    return {"id": deal_id, "properties": properties}


def make_deal_from_payload(job: Job, payload: dict, save=True) -> Deal:
    """Persist one Deal built from a raw HubSpot payload via transform_deal."""
    from apps.extraction.data_transformer import transform_deal

    data = transform_deal(payload)
    deal = Deal(
        id=uuid.uuid4(),
        job=job,
        _scan_id=str(job.id),
        _tenant_id=job._tenant_id or 'default',
        **data,
    )
    if save:
        deal.save()
    return deal
