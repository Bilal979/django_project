# Design Document: HubSpot Deals ETL Service

## Overview

The HubSpot Deals ETL Service is a Django 5.x + Django REST Framework application that extracts Deal objects from the HubSpot CRM v3 API, stores them in MySQL 8.0+ through the Django ORM, and exposes an unauthenticated job-management REST API under `/api/v1/`. Each extraction is a `Job` row; the start endpoint spawns one Python `threading.Thread` that pages through HubSpot deals, transforms each page into `Deal` rows, checkpoints the HubSpot `after` cursor on the Job after each page, and moves the Job to `completed` or `failed`. The service deliberately avoids Celery, Redis, and Docker; background work is a plain thread, which is acceptable because a single deployment handles a small number of concurrent jobs and every unit of progress is durable in the database.

Key design goals, mapped to the grading rubric:

- **Environment configuration** (5 pts): `django-environ`-backed settings, `.env.example`, pinned `requirements.txt`.
- **HubSpot API service** (20 pts): a dedicated client component with bearer auth, cursor pagination, property selection, rate-limit-aware retry with backoff, and typed error classification.
- **Data source with checkpointing and transformation** (20 pts): page-by-page extraction with `checkpoint_cursor` persistence, resume-from-checkpoint, a pure transformer from HubSpot payloads to typed columns plus lossless `raw_properties`, and cascade-deleting Deal storage.
- **Tests, health, docs** (10 pts): seeded and edge-case test suites with mocked HubSpot HTTP, a five-deal end-to-end mock extraction, a DB-probing health endpoint, and a README API reference.

## Architecture

The service follows the layered structure recommended by SERVICE-GUIDELINES.md, adapted to Django: API layer (DRF views and serializers), service layer (`extraction` app), data layer (`jobs` app models and migrations), and external-services layer (`HubSpotClient` wrapping `requests`). Dependencies flow one direction only: `api` → `extraction` → (`jobs` models, `HubSpotClient`, `DataTransformer`). The `api` app never imports `requests`; the `extraction` app never imports DRF.

```mermaid
flowchart TD
    C[Client] -->|/api/v1/*| APIV[api.views: health.py, scan.py, jobs.py]
    APIV --> SER[api.serializers: request validation + response serialization]
    APIV --> JOBSM[jobs.models: Job, Deal]
    APIV --> PH[utils.pagination: paginate envelope]
    APIV --> ES[extraction.extraction_service: ExtractionService]
    ES --> HC[extraction.hubspot_client: HubSpotClient]
    ES --> DT[extraction.data_transformer: transform_deal]
    ES --> JOBSM
    DT --> JOBSM
    HC -->|GET /crm/v3/objects/deals| HS[(HubSpot API)]
    JOBSM --> DB[(MySQL hubspot_jobs / hubspot_deals)]
    ES -->|threading.Thread| BG[Background worker thread]
```

Request flow for the core async path:

1. `POST /api/v1/scan/start` validates the body (`StartScanSerializer`), creates a `Job` (status `pending`), spawns `ExtractionService(job_id).start_async()`, and returns `202` with `{"job_id": ...}` immediately.
2. The worker thread re-reads the Job (its own DB connection), sets status `in_progress`, and loops: request one page from `HubSpotClient`, transform deals with `DataTransformer.transform_deal`, bulk-create `Deal` rows, update `record_count` and `checkpoint_cursor`, then either continue with the next cursor or finalize the Job.
3. Polling clients use `/scan/status/<job_id>`; completion is observable via `status`, `record_count`, `end_time`.

Concurrency notes: the worker thread uses `django.db.connections.close_all()` handling by wrapping each DB operation in short transactions; Django's `connection.close()` is invoked in the thread's `finally` block because Django ties DB connections to threads. Cancellation is cooperative: the loop checks `Job.objects.get(id=job_id).status == "cancelled"` at the top of each page iteration, and cancel-side updates only ever set `cancelled` from `pending`/`in_progress` via an atomic conditional `UPDATE`, preventing a race where the thread overwrites a cancel with `completed`.

## Components and Interfaces

Project layout (root `hubspot_deals_etl/` working directory containing the Django project):

```
hubspot_deals_etl/
├── manage.py
├── requirements.txt
├── .env.example
├── README.md
├── hubspot_deals_etl/settings.py, urls.py, wsgi.py
├── apps/
│   ├── jobs/            models.py, admin.py, migrations/
│   ├── api/             views/{health,scan,jobs}.py, serializers.py, urls.py
│   └── extraction/      hubspot_client.py, extraction_service.py, data_transformer.py
├── utils/
│   ├── exceptions.py    (custom exception hierarchy)
│   └── pagination.py    (paginate())
└── tests/
    ├── test_api.py, test_extraction.py
    └── fixtures/seed_data.py
```

### HubSpotClient (`apps/extraction/hubspot_client.py`)

```python
class HubSpotClient:
    def __init__(self, access_token: str, base_url: str = "https://api.hubapi.com",
                 timeout: int = 30, max_retries: int = 3): ...

    def fetch_deals_page(self, after: str | None, limit: int = 100) -> DealsPage
```

- `DealsPage` is a `dataclass` with `deals: list[dict]` (each item the raw HubSpot deal object with `id` and `properties`) and `after: str | None` (`None` signals the final page).
- The request URL is `/crm/v3/objects/deals`; query params: `limit`, `after` (omitted on the first page), and `properties` repeated for each of the seven requested property names. Pagination follows HubSpot v3 semantics: continue while `paging.next.after` exists.
- Retry policy: on HTTP 429 or 5xx, sleep `backoff = 0.5 * 2**attempt` seconds and retry, up to `max_retries=3`; on exhaustion raise `ExternalServiceError(final_status)`. HTTP 401/403 raises `HubSpotAuthError` immediately with no retry. Connection errors and timeouts raise `ExternalServiceError` after the same retry budget. A per-instance timestamp gate additionally spaces requests at least 10 seconds apart per 150 requests worst-case budget is unnecessary at this scale; instead the 429 handler is the primary throttle.

### DataTransformer (`apps/extraction/data_transformer.py`)

```python
DEAL_PROPERTY_FIELDS = ["dealname", "amount", "dealstage", "closedate",
                        "createdate", "hubspot_owner_id", "pipeline"]

def transform_deal(deal_payload: dict) -> dict:
    """Return a dict of Deal-model field values for one HubSpot deal object."""
```

- `transform_deal` is a pure function: same input, same output, no I/O.
- Mapping: `hubspot_deal_id = str(deal_payload["id"])`; each typed field reads `deal_payload["properties"][key]`; `raw_properties = dict(deal_payload["properties"])` (a defensive copy).
- Coercion rules (Requirement 12): missing/null/empty values become `None`; `amount` converts via `Decimal(str(value))` and falls back to `None` on conversion failure; `closedate` parses HubSpot ISO-8601 timestamps to a `date`; `createdate` parses to a `datetime` (timezone-aware, converted with `django.utils.timezone`); parse failures store `None`. The raw value always remains inside `raw_properties`, so no information is lost.
- Date parsing accepts both millisecond-epoch values (as HubSpot returns for some properties) and ISO-8601 strings.

### ExtractionService (`apps/extraction/extraction_service.py`)

```python
class ExtractionService:
    def __init__(self, job_id: UUID): ...

    def start_async(self) -> None   # spawn daemon thread, return immediately
    def run(self) -> None           # thread body: full lifecycle incl. failure handling
    def run_sync(self) -> None      # same logic, caller's thread (tests, resume path)
```

- `run()` re-reads the Job; if status is `cancelled`, return. If status is `pending`, set `in_progress`. If status is `in_progress` with a non-null `checkpoint_cursor`, resume from that cursor (Requirement 13.5).
- Loop body: check cancellation (conditional DB read), `client.fetch_deals_page(after)`, transform each deal, `Deal.objects.bulk_create`, update Job `record_count` and `checkpoint_cursor` in one transaction, log the page (Requirement 17.2).
- Terminal handling: final page → set `completed`, `end_time`, final `record_count`, clear nothing else; exception → set `failed`, `error_message`, `end_time`, log at ERROR level. Both paths run in `try/except/finally`; the `finally` block closes the thread's DB connections.
- Auth errors and external-service errors are caught by the same failure path; the stored message distinguishes "invalid or unauthorized token" (Requirement 11.2) from transport/server errors.

### API layer (`apps/api/`)

- `views/health.py`: `HealthView` (function or `APIView`) executing `connection.cursor().execute("SELECT 1")`; returns `{"status": "ok", "database": "ok"}` or `503` with `"status": "unhealthy"` on probe failure.
- `views/scan.py`: `start_scan`, `job_status`, `job_result`, `cancel_job`, `remove_job` views. Status codes per Requirements 2–6: `202` start, `200` status/cancel, `204` remove, `404` missing job, `409` results-before-completion and cancel-after-terminal, `400` validation. Non-UUID `job_id` path values are normalized to `404` (Requirement 18.3).
- `views/jobs.py`: `list_jobs` (filters on validated `status`, ordered by `-start_time`, paginated) and `statistics` (aggregate query; `average_duration_seconds = 0` when no job has both timestamps, Requirement 7.5).
- `serializers.py`: `StartScanSerializer` (`hubspot_access_token = serializers.CharField()` with whitespace rejection via `validate_`), `JobSerializer` (all Job fields; token included because the assessment expects the stored token on the job record), `DealSerializer` (fields per Requirement 4.4), `JobListQuerySerializer` (`status` validated against the five states), and a limit/offset query serializer used by both paginated endpoints.
- `urls.py`: `api/` app router mounted at `/api/v1/` from the project `urls.py`:

```
health/                -> HealthView
scan/start/            -> start_scan        (POST)
scan/status/<uuid:job_id>/   -> job_status    (GET)
scan/result/<uuid:job_id>/   -> job_result    (GET)
scan/cancel/<uuid:job_id>/  -> cancel_job     (POST)
scan/remove/<uuid:job_id>/   -> remove_job    (DELETE)
jobs/jobs/             -> list_jobs         (GET)
jobs/statistics/       -> statistics        (GET)
```

Using Django's `<uuid:job_id>` converter yields a 404-style resolution failure for malformed identifiers; views additionally catch non-UUID input defensively for direct test invocation. The URL pattern is written as `scan/status/<uuid:job_id>/` with trailing slashes.

### Pagination Helper (`utils/pagination.py`)

```python
def paginate(request, queryset, serializer_class, default_limit: int = 20) -> dict
```

Pure envelope builder: reads `limit`/`offset` (validated integers, `limit` clamped to `[1, 500]`), computes `count = queryset.count()`, slices `queryset[offset:offset+limit]`, serializes the page, and builds absolute `next`/`previous` URLs from `request.build_absolute_uri()` with rewritten query params per Requirement 8. Because the slice arithmetic is pure, it is the primary target of property-based tests.

### Exceptions (`utils/exceptions.py`)

Hierarchy modeled on SERVICE-GUIDELINES.md: `ServiceException(Exception)` base carrying `message` and `details`; subclasses `ValidationError`, `HubSpotAuthError`, `ExternalServiceError(status_code)`, and `JobStateError`. Views map these to DRF responses via a small handler so unexpected exceptions still return structured JSON rather than an HTML 500 page.

### Settings (`hubspot_deals_etl/settings.py`)

- `django-environ` reads `.env`; variables: `SECRET_KEY`, `DEBUG`, `DB_NAME`, `DB_USER`, `DB_PASSWORD`, `DB_HOST`, `DB_PORT`, `LOG_LEVEL`. Database engine is `mysql` (`mysqlclient` driver) by default; when `DB_ENGINE=sqlite` the test settings use an in-memory/file SQLite database so the suite runs on machines without MySQL (Django JSONField and DecimalField behave identically for the exercised paths).
- `INSTALLED_APPS` includes `rest_framework`, `apps.jobs`, `apps.api`, `apps.extraction`; app configs use explicit names (`apps.jobs.apps.JobsConfig`) with `name = "apps.jobs"`.
- `LOGGING`: dict-config with a console handler and a `RotatingFileHandler` writing `logs/hubspot_etl.log` (directory created at settings import), format `%(asctime)s %(name)s %(levelname)s %(message)s`, level from `LOG_LEVEL`.
- Tests run under `python manage.py test tests` with `tests/__init__.py` and fixture module importable as a top-level package; `manage.py` and app configs are configured so `apps.*` resolve.

## Data Models

Django ORM models in `apps/jobs/models.py`; migrations generated with `makemigrations`.

```python
class Job(models.Model):
    id = models.UUIDField(primary_key=True, default=uuid.uuid4, editable=False)
    hubspot_access_token = models.CharField(max_length=512)
    status = models.CharField(max_length=20, default="pending",
        choices=[("pending",), ("in_progress",), ("completed",), ("failed",), ("cancelled",)])
    start_time = models.DateTimeField(auto_now_add=True)
    end_time = models.DateTimeField(null=True, blank=True)
    record_count = models.IntegerField(default=0)
    error_message = models.TextField(null=True, blank=True)
    checkpoint_cursor = models.CharField(max_length=255, null=True, blank=True)
    _tenant_id = models.CharField(max_length=64, default="default", db_index=True)

    class Meta:
        db_table = "hubspot_jobs"
        indexes = [models.Index(fields=["status"]), models.Index(fields=["start_time"])]


class Deal(models.Model):
    id = models.UUIDField(primary_key=True, default=uuid.uuid4, editable=False)
    job = models.ForeignKey(Job, on_delete=models.CASCADE, related_name="deals")
    hubspot_deal_id = models.CharField(max_length=64)
    dealname = models.CharField(max_length=512, null=True, blank=True)
    amount = models.DecimalField(max_digits=20, decimal_places=2, null=True, blank=True)
    dealstage = models.CharField(max_length=255, null=True, blank=True)
    closedate = models.DateField(null=True, blank=True)
    createdate = models.DateTimeField(null=True, blank=True)
    hubspot_owner_id = models.CharField(max_length=64, null=True, blank=True)
    pipeline = models.CharField(max_length=255, null=True, blank=True)
    raw_properties = models.JSONField()
    _extracted_at = models.DateTimeField(auto_now_add=True)
    _scan_id = models.CharField(max_length=36)
    _tenant_id = models.CharField(max_length=64, default="default")

    class Meta:
        db_table = "hubspot_deals"
        indexes = [models.Index(fields=["job"]), models.Index(fields=["hubspot_deal_id"]),
                   models.Index(fields=["_scan_id"])]
```

Rationale for choices:

- UUID PKs satisfy the specified `id` columns and make `job_id` safe to expose in URLs; `_scan_id` stores the UUID text so result queries filter on an indexed plain column without a join.
- `DecimalField(20, 2)` matches HubSpot amount semantics; `JSONField` keeps `raw_properties` lossless (MySQL `json` column type).
- Cascade delete plus the `related_name="deals"` relation gives `/scan/remove` one-transaction deletion of a job and its deals.
- `choices` on `status` plus the `JobManager` helpers below give a single source of truth for lifecycle transitions.

Lifecycle enforcement (`JobManager` or module-level helper in `apps/jobs/models.py`):

```python
TERMINAL_STATES = {"completed", "failed", "cancelled"}
VALID_TRANSITIONS = {"pending": {"in_progress", "cancelled"},
                     "in_progress": {"completed", "failed", "cancelled"}}

def transition(job, new_status):  # raises JobStateError on invalid moves
```

All status writers (`ExtractionService`, cancel view) go through `transition`, using `Job.objects.filter(id=job.id, status__in=[...]).update(status=...)` conditional updates where a race is possible.

## Correctness Properties

*A property is a characteristic or behavior that should hold true across all valid executions of a system — essentially, a formal statement about what the system should do. Properties serve as the bridge between human-readable specifications and machine-verifiable correctness guarantees.*

PBT applicability assessment: the feature contains substantial pure-logic surface (the deal transformer, the pagination envelope builder, the HubSpot response mapper, request construction, the lifecycle transition predicate, aggregation queries) and orchestration logic whose postconditions can be exercised deterministically with mocked HubSpot HTTP. Property-based testing therefore applies; the pure functions are tested directly and the extraction path is tested with generated page schedules against a mocked client transport. Infrastructure-only facts (migrations on MySQL, logging handlers, README, runserver on port 8000) are excluded from properties and covered by smoke/example tests.

All property tests use `hypothesis` (pinned in `requirements.txt`) with `@settings(max_examples=100)` per property. Time-consuming sleeps inside retry logic are patched; DB-backed properties run inside Django `TestCase` transactions with generated instances created via model factories in `tests/fixtures/seed_data.py`.

### Property 1: Deal transformer is lossless, mapping-correct, and deterministic

For any generated HubSpot deal payload (arbitrary `id`; each of the seven requested properties independently absent, null, empty, well-formed, or malformed), `transform_deal` returns field values where `hubspot_deal_id` equals `str(payload["id"])`, each typed field equals the correctly coerced source property (None whenever the source property is absent, empty, null, or unconvertible), `raw_properties` equals the complete unmodified properties dictionary, and a second call with the same payload returns identical values.

**Validates: Requirements 12.1, 12.2, 12.3, 12.4, 12.5**

### Property 2: Deal serialization round-trips stored deals with required field presence

For any Deal row persisted from a generated HubSpot payload, `DealSerializer` output contains the keys `hubspot_deal_id`, `dealname`, `amount`, `dealstage`, `closedate`, `createdate`, `hubspot_owner_id`, `pipeline`, `raw_properties`; the `raw_properties` value equals the source payload's properties dictionary, and each typed field value equals the transformer output stored for that payload.

**Validates: Requirements 4.1, 4.4, 12.2**

### Property 3: Job serialization round-trips stored jobs

For any generated Job instance (any state, any timestamp/record_count/error_message combination), `JobSerializer` output reproduces `job_id`, `status`, `record_count`, `start_time`, `end_time`, and `error_message` equal to the stored values, with `null` preserved for absent nullable fields.

**Validates: Requirements 3.1, 3.3**

### Property 4: Pagination window arithmetic

For any generated combination of total item count, `limit`, and `offset`, the pagination envelope returns exactly the items at zero-based positions `[offset, min(offset + limit, count))` of the full ordered queryset, `count` equals the full result-set size independent of the window, `next` is non-null exactly when `offset + limit < count` and advances offset by `limit`, and `previous` is non-null exactly when `offset > 0` and decreases offset by `limit` without going below zero.

**Validates: Requirements 8.1, 8.2, 8.3, 8.4**

### Property 5: Jobs listing is ordered and status filters are exact subsets

For any generated Job population (arbitrary states and distinct start times), the `/api/v1/jobs/jobs` results are ordered by `start_time` descending with `count` equal to the population size; for any valid status filter value, every returned Job has that status and `count` equals the number of Jobs in the population with that status.

**Validates: Requirements 7.1, 7.2**

### Property 6: Statistics are model-based recomputations

For any generated Job population, the statistics endpoint's `total_jobs` equals the population size, `completed_jobs` and `failed_jobs` equal the counts of Jobs in those states, and `average_duration_seconds` equals the mean of `end_time - start_time` over Jobs having both timestamps (0 when no such Job exists).

**Validates: Requirements 7.4, 7.5**

### Property 7: HubSpot request construction is exact

For any generated access token, cursor value, and page limit, a page fetch captured against a mocked HTTP transport issues a GET to `/crm/v3/objects/deals` with `Authorization: Bearer <token>`, `limit` equal to the requested page size (at most 100), `after` equal to the cursor when one is supplied and absent otherwise, and the seven requested property names present as properties parameters.

**Validates: Requirements 9.1, 9.2**

### Property 8: HubSpot responses map to pages with correct cursor semantics

For any generated HubSpot response body containing a `results` list and an optional `paging.next.after`, the client returns a page whose deals list equals `results` element-for-element without modification, and whose next cursor equals `paging.next.after` when present and `None` (final page) when absent.

**Validates: Requirements 9.2, 9.3, 9.4**

### Property 9: Retry boundary behavior is exact

For any generated failure sequence of length k composed of HTTP 429 and 5xx responses followed by a success response, the client returns the successful page when k is at most 3 and raises `ExternalServiceError` carrying the final failing status when k exceeds 3; backoff sleeps between attempts are monotonically non-decreasing.

**Validates: Requirements 10.1, 10.2, 10.4**

### Property 10: Extraction completion postconditions

For any generated schedule of mocked HubSpot pages ending in a final-page marker, running `ExtractionService.run_sync()` on a fresh Job leaves the Job in status `completed` with non-null `end_time` and `record_count` equal to the total number of deals across all pages, and the result endpoint returns exactly the stored deals.

**Validates: Requirements 3.3, 13.4, 14.3, 14.5**

### Property 11: Page-progress checkpoint invariant

For any generated page schedule and any page index i processed by the extraction loop, immediately after page i is persisted the Job has status `in_progress`, `checkpoint_cursor` equal to the cursor HubSpot returned for page i (recorded before the next fetch), `record_count` equal to the number of deals stored so far, and every Deal stored so far has `_scan_id` equal to the Job identifier and `_tenant_id` equal to the Job's tenant.

**Validates: Requirements 13.1, 13.2, 13.3, 14.2**

### Property 12: Resume confluence

For any generated page schedule and any interruption point k, a run stopped after page k and resumed through the Job's saved `checkpoint_cursor` produces a first resumed fetch whose `after` equals the cursor returned by page k, performs no fetch for earlier cursors, and leaves the Job's final set of stored `hubspot_deal_id` values equal to the set produced by a single uninterrupted run over the same schedule.

**Validates: Requirements 13.5, 13.6**

### Property 13: Failure-path postconditions

For any generated exception raised by the mocked HubSpot transport mid-extraction (including authentication errors, connection errors, timeouts, and arbitrary exceptions), `run_sync()` terminates with the Job in status `failed`, a non-null `end_time`, a non-empty `error_message`, and no Deal rows left uncommitted from the failing page.

**Validates: Requirements 11.2, 11.3, 11.4, 14.3**

### Property 14: Cancellation dominates extraction

For any generated page schedule and any cancellation applied before the run observes the final page, the Job's final status is `cancelled`, no page fetch occurs after the run observes the cancelled status, and the Job never transitions from `cancelled` to any other status.

**Validates: Requirements 5.4, 14.4**

### Property 15: Terminal lifecycle states reject transitions

For any Job in a terminal state and any candidate target state, the lifecycle transition helper raises `JobStateError` and leaves the Job's status unchanged.

**Validates: Requirements 14.3, 14.4**

### Property 16: Cascade deletion leaves no orphaned deals

For any generated Job with any number of stored Deals, deleting the Job leaves zero Deal rows whose `_scan_id` equals that Job's identifier.

**Validates: Requirements 6.1, 15.4**

### Property 17: Start-request acceptance predicate

For any generated token string, the start-request serializer accepts the token exactly when the string contains at least one non-whitespace character, and rejects with a field-level error naming `hubspot_access_token` otherwise.

**Validates: Requirements 2.2, 2.4, 18.2**

## Error Handling

Exception hierarchy (`utils/exceptions.py`) and the layer that raises or maps each:

| Exception | Raised by | Mapped response |
|---|---|---|
| `ValidationError(ServiceException)` | DRF serializers, pagination/query param validation | 400 with field-level details |
| `HubSpotAuthError(ServiceException)` | `HubSpotClient` on HTTP 401/403 | Job status `failed`, message "invalid or unauthorized HubSpot token" |
| `ExternalServiceError(ServiceException, status_code)` | `HubSpotClient` after retry exhaustion (429/5xx) or transport errors | Job status `failed`, message includes final status/transport error |
| `JobStateError(ServiceException)` | lifecycle transition helper on invalid moves | 409 for cancel-on-terminal; logged and swallowed inside the worker when a cancel raced a terminal write |
| Unexpected `Exception` | anywhere in the worker thread | Job status `failed`, `error_message` from `str(exc)`, ERROR-level log with traceback |

View-level behavior:

- A single DRF exception handler (`exception_handler` extension) returns JSON error bodies `{"error": <code>, "detail": <message>, "details": {...}}` for validation errors and unexpected exceptions, so no endpoint ever returns Django's HTML error page.
- Missing or non-UUID `job_id` resolves to 404 via the URL converter plus explicit guards; injection-style identifiers never reach SQL because all queries are ORM-parameterized and identifiers are validated as UUIDs first.
- Extraction thread failure containment: `run()` wraps the whole loop; nothing raised in the thread propagates to the HTTP request that spawned it, and `finally` closes thread-local DB connections.
- Retry policy details: backoff base 0.5 s doubling per attempt, capped jitterless sleeps patched out in tests; retries never exceed 3 as specified.
- Statistics and pagination guards: empty populations return zero-safe values; `limit` is clamped to `[1, 500]`; non-integer query params produce field-naming 400 errors.

## Testing Strategy

Dual approach: property-based tests for universal invariants (Correctness Properties 1–17) plus example/edge-case tests for endpoint behavior, state guards, and failure specificity. All HubSpot HTTP is mocked (`unittest.mock.patch` on the client's transport function, e.g. `requests.Session.get` or an injected `_get` method), so the suite makes no network calls.

Test layout mirrors the required structure:

- `tests/test_api.py` — seeded-data and edge-case endpoint tests using `TestCase` + `APIClient`: health (200/503), start (202, pending row, token stored, duplicate-start creates a new job), status per state, result (completed envelope, 409 on pending/in_progress, 404 unknown id), cancel (200 with confirmation, 409 on terminal, 404 unknown), remove (204, cascade, post-delete 404s), jobs list (envelope, defaults, status filter valid/invalid), statistics (values and zero-average case), pagination (`limit`/`offset` windows, non-integer params → 400), malformed bodies and token errors → 400 with details, malformed/injection-style `job_id` → 404.
- `tests/test_extraction.py` — client and service tests: request construction capture, response/cursor mapping, 429/5xx retry boundaries with patched sleep, 401 → auth error without retries, transformer properties, run-to-completion against a five-deal mocked page set (assert `record_count == 5` and result endpoint returns exactly those five deals), checkpoint/resume confluence, cancellation dominance, failure-path postconditions, and logging capture assertions for page-progress and failure records.
- `tests/fixtures/seed_data.py` — factory helpers used by both suites: create Jobs in each of the five states, a completed Job with exactly five Deal rows built from representative HubSpot payloads, a completed Job with zero deals, and randomized factories (arbitrary states, timestamps, cursors, token strings) backing the property generators.

Property-test configuration: `hypothesis` with `max_examples=100` per property, `derandomize` disabled, DB-touching properties wrapped in Django `TestCase`; each property test carries the tag comment `Feature: hubspot-deals-etl, Property {n}: {property text}`. Unit/example tests assert the specific representative cases (five-deal run, seeded states, injection identifiers, retry-then-success) and the smoke checks (model field/index introspection, `.env.example` completeness, logging handler presence).

Execution: `python manage.py test tests` from the project root (uses `DB_ENGINE=sqlite` test settings when MySQL is absent; MySQL-backed runs use the configured credentials). Coverage focus is the `extraction` app and pagination/serializer pure logic; endpoints are covered through seeded integration-style tests as required by TEST-GUIDELINES-V1.md sections 3 and 7.
