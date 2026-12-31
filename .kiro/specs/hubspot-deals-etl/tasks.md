# Implementation Plan: HubSpot Deals ETL Service

## Overview

Build the Django 5.x + DRF service from scratch at the workspace root following the project layout in the design document: scaffold and environment configuration first, then the data layer (Job/Deal models, lifecycle helper, migrations), shared utilities (exceptions, pagination), the HubSpot client, the pure data transformer, the thread-based extraction service with checkpointing, the DRF API layer, and finally the seeded/edge-case/property test suites and README. Every component lands with its tests as optional companion sub-tasks so the rubric-critical behaviors (five-deal mock extraction, endpoint error codes, health check, API docs) are verified incrementally. All HubSpot HTTP is mocked with `unittest.mock`; no network calls occur in tests.

## Tasks

- [x] 1. Scaffold Django project and environment configuration
  - [x] 1.1 Create project layout, settings, env handling, and pinned dependencies
    - Create the directory tree from the design (project package `hubspot_deals_etl/`, `apps/jobs`, `apps/api`, `apps/extraction`, `utils/`, `tests/` with `__init__.py` files and `tests/fixtures/`)
    - Write `manage.py`, `hubspot_deals_etl/settings.py` reading `SECRET_KEY`, `DEBUG`, `LOG_LEVEL`, `DB_*` variables via `django-environ`, defaulting the DB engine to MySQL with a `DB_ENGINE=sqlite` override for tests
    - Configure `INSTALLED_APPS` (`rest_framework`, the three `apps.*` configs), `LOGGING` with console plus rotating file handler writing `logs/hubspot_etl.log`, and `hubspot_deals_etl/urls.py` mounting the `api` router at `/api/v1/`
    - Write `.env.example` listing every environment variable with safe placeholders and `requirements.txt` with pinned versions (Django, djangorestframework, mysqlclient, requests, django-environ, hypothesis)
    - _Requirements: 16.1, 16.2, 16.3, 17.1_

- [x] 2. Implement jobs app data models and lifecycle enforcement
  - [x] 2.1 Implement the Job model
    - Add `Job` in `apps/jobs/models.py` with UUID PK, `hubspot_access_token`, `status` choices/default `pending`, `start_time` (auto), nullable `end_time`, `record_count`, `error_message`, `checkpoint_cursor`, `_tenant_id`, `db_table = "hubspot_jobs"`, and indexes on `status` and `start_time`
    - _Requirements: 15.1, 15.3, 14.1_
  - [x] 2.2 Implement the Deal model and lifecycle transition helper
    - Add `Deal` with UUID PK, cascade FK to Job (`related_name="deals"`), all seven typed nullable deal fields, `raw_properties` JSONField, `_extracted_at`, `_scan_id`, `_tenant_id`, `db_table = "hubspot_deals"`, and indexes on `job`, `hubspot_deal_id`, `_scan_id`
    - Add `TERMINAL_STATES`, `VALID_TRANSITIONS`, and the `transition(job, new_status)` helper raising `JobStateError` on invalid moves, plus `end_time` stamping for terminal writes
    - _Requirements: 15.2, 15.3, 15.4, 14.2, 14.3, 14.4, 14.5_
  - [x] 2.3 Generate migrations and register admin
    - Run `makemigrations jobs` producing the initial migration creating both tables and the five indexes; register Job and Deal in `apps/jobs/admin.py`; smoke-check `migrate` succeeds against the configured DB
    - _Requirements: 15.3, 15.5_
  - [ ]* 2.4 Write model property and structure tests
    - **Property 16: Cascade deletion leaves no orphaned deals**
    - **Validates: Requirements 6.1, 15.4**
    - **Property 15: Terminal lifecycle states reject transitions**
    - **Validates: Requirements 14.3, 14.4**
    - Add example assertions that model field names, nullability, `db_table`, and index fields match the specification (15.1, 15.2, 15.3)

- [x] 3. Implement shared utilities
  - [x] 3.1 Implement the exception hierarchy
    - Create `utils/exceptions.py` with `ServiceException` (message/details), `ValidationError`, `HubSpotAuthError`, `ExternalServiceError(status_code)`, and `JobStateError`
    - _Requirements: 11.1, 11.2, 10.4_
  - [x] 3.2 Implement the pagination helper
    - Create `utils/pagination.py` with `paginate(request, queryset, serializer_class, default_limit=20)` computing `count`, slicing `[offset:offset+limit]`, clamping `limit` to `[1, 500]`, defaulting `limit=20`/`offset=0`, and building absolute `next`/`previous` URLs per the window arithmetic
    - _Requirements: 8.1, 8.2, 8.3, 8.4, 8.5_
  - [ ]* 3.3 Write pagination property and edge tests
    - **Property 4: Pagination window arithmetic**
    - **Validates: Requirements 8.1, 8.2, 8.3, 8.4**
    - Add edge tests for defaults (8.5) and non-integer `limit`/`offset` returning 400 naming the parameter (18.4)

- [x] 4. Implement the HubSpot client
  - [x] 4.1 Implement page fetching, request construction, and response mapping
    - Create `apps/extraction/hubspot_client.py` with `DealsPage` dataclass (`deals`, `after`) and `HubSpotClient.fetch_deals_page(after, limit=100)` issuing GET `/crm/v3/objects/deals` with bearer header, `limit`, optional `after`, and the seven `properties` params; map `results` unmodified and `paging.next.after` to the next cursor (`None` on final page)
    - _Requirements: 9.1, 9.2, 9.3, 9.4_
  - [x] 4.2 Implement retry/backoff and error classification
    - Retry 429 and 5xx responses up to 3 times with `0.5 * 2**attempt` second sleeps; raise `ExternalServiceError(final_status)` on exhaustion and for connection/timeout errors; raise `HubSpotAuthError` immediately for 401/403 without retrying
    - _Requirements: 10.1, 10.2, 10.3, 10.4, 11.1, 11.4_
  - [ ]* 4.3 Write client property and example tests with mocked transport
    - **Property 7: HubSpot request construction is exact**
    - **Validates: Requirements 9.1, 9.2**
    - **Property 8: HubSpot responses map to pages with correct cursor semantics**
    - **Validates: Requirements 9.2, 9.3, 9.4**
    - **Property 9: Retry boundary behavior is exact**
    - **Validates: Requirements 10.1, 10.2, 10.4**
    - Add example tests: 401 raises auth error with zero retries/sleeps (11.1), one 429 then success returns the page (10.3)

- [x] 5. Implement the deal data transformer
  - [x] 5.1 Implement `transform_deal`
    - Create `apps/extraction/data_transformer.py` with `DEAL_PROPERTY_FIELDS` and pure `transform_deal(payload)` mapping `id` to `hubspot_deal_id`, coercing the seven properties (None for absent/empty/null/unconvertible values, `Decimal` amount, date/datetime parsing accepting ISO-8601 and epoch-milliseconds), and copying the full properties dict into `raw_properties`
    - _Requirements: 12.1, 12.2, 12.3, 12.4, 12.5_
  - [ ]* 5.2 Write transformer property tests
    - **Property 1: Deal transformer is lossless, mapping-correct, and deterministic**
    - **Validates: Requirements 12.1, 12.2, 12.3, 12.4, 12.5**
    - Configure the hypothesis generator to independently omit/null/empty/malform each property and include unicode and large amount values

- [x] 6. Implement the extraction service
  - [x] 6.1 Implement the run loop with checkpointing and completion
    - Create `apps/extraction/extraction_service.py` with `ExtractionService(job_id)` exposing `start_async()` (daemon thread), `run()`, and `run_sync()`; transition `pending` → `in_progress`, resume from `checkpoint_cursor` when present, loop fetch → transform → `bulk_create` Deal rows with `_scan_id`/`_tenant_id` → update `record_count` and `checkpoint_cursor` in one transaction, log page progress, and finalize as `completed` with `end_time` and final count on the final page
    - _Requirements: 13.1, 13.2, 13.3, 13.4, 13.5, 3.3, 14.2, 17.2_
  - [x] 6.2 Implement failure and cancellation handling
    - Wrap the loop so any exception sets `failed` with `error_message` and `end_time`, maps `HubSpotAuthError` to the invalid-token message, logs at ERROR level with job id, closes thread DB connections in `finally`; check cancellation at each page iteration and exit without overwriting `cancelled`, relying on conditional status updates
    - _Requirements: 11.2, 11.3, 11.4, 5.4, 14.3, 17.3_
  - [ ]* 6.3 Write extraction property and five-deal example tests with mocked client
    - **Property 10: Extraction completion postconditions**
    - **Validates: Requirements 3.3, 13.4, 14.3, 14.5**
    - **Property 11: Page-progress checkpoint invariant**
    - **Validates: Requirements 13.1, 13.2, 13.3, 14.2**
    - **Property 12: Resume confluence**
    - **Validates: Requirements 13.5, 13.6**
    - **Property 13: Failure-path postconditions**
    - **Validates: Requirements 11.2, 11.3, 11.4, 14.3**
    - **Property 14: Cancellation dominance**
    - **Validates: Requirements 5.4, 14.4**
    - Add the five-deal mocked-page example: job completes with `record_count == 5` and stored deals match the mock payloads (19.5)

- [x] 7. Checkpoint - Ensure all tests pass
  - Ensure all tests pass, ask the user if questions arise.

- [x] 8. Implement the API layer
  - [x] 8.1 Implement serializers and request validation
    - Create `apps/api/serializers.py` with `StartScanSerializer` (required non-whitespace `hubspot_access_token`), `JobSerializer`, `DealSerializer` (nine result fields incl. `raw_properties`), and query serializers for status filter, limit, and offset
    - _Requirements: 2.1, 2.2, 2.5, 3.1, 4.4, 7.2, 7.3, 18.1, 18.2_
  - [ ]* 8.2 Write serializer property tests
    - **Property 2: Deal serialization round-trips stored deals with required field presence**
    - **Validates: Requirements 4.1, 4.4, 12.2**
    - **Property 3: Job serialization round-trips stored jobs**
    - **Validates: Requirements 3.1, 3.3**
    - **Property 17: Start-request acceptance predicate**
    - **Validates: Requirements 2.2, 2.4, 18.2**
  - [x] 8.3 Implement the health view
    - Create `apps/api/views/health.py` probing the DB with `SELECT 1`, returning 200 `{"status": "ok", "database": "ok"}` or 503 with degraded status on probe failure
    - _Requirements: 1.1, 1.2, 1.3_
  - [ ]* 8.4 Write health tests including the degraded path
    - Happy-path example asserting 200 and body fields (1.1, 1.2); mock the connection cursor to raise and assert 503 with degraded body (1.3)
  - [x] 8.5 Implement scan views
    - Create `apps/api/views/scan.py`: start (validate → create pending Job storing token → spawn extraction thread → 202 with `job_id`, duplicates allowed), status (200 body or 404), result (completed-only paginated envelope via `paginate`, else 409/404), cancel (pending/in_progress → `cancelled` with 200 confirmation, terminal → 409, missing → 404), remove (delete Job with cascade → 204, missing → 404); guard non-UUID job ids to 404
    - _Requirements: 2.1, 2.2, 2.3, 2.4, 2.5, 3.1, 3.2, 4.1, 4.2, 4.3, 5.1, 5.2, 5.3, 6.1, 6.2, 6.3, 18.3_
  - [x] 8.6 Implement jobs list and statistics views
    - Create `apps/api/views/jobs.py`: list ordered by `-start_time` with validated status filter and pagination envelope; statistics aggregating `total_jobs`, `completed_jobs`, `failed_jobs`, and mean duration over jobs with both timestamps (0 when none)
    - _Requirements: 7.1, 7.2, 7.3, 7.4, 7.5_
  - [x] 8.7 Wire API URL routing and JSON error handling
    - Create `apps/api/urls.py` with all eight `/api/v1/` routes using `<uuid:job_id>` converters and trailing slashes, mounted from the project urls; add the DRF exception handler extension returning structured JSON for validation and unexpected errors
    - _Requirements: 1.1, 2.1, 3.1, 4.1, 5.1, 6.1, 7.1, 7.4, 8.1, 18.2_

- [x] 9. Checkpoint - Ensure all tests pass
  - Ensure all tests pass, ask the user if questions arise.

- [x] 10. Write seeded-data and edge-case test suites
  - [x] 10.1 Implement seed data fixtures
    - Create `tests/fixtures/seed_data.py` with factories creating Jobs in all five states (with timestamps, cursors, error messages), a completed Job with exactly five Deal rows from representative HubSpot payloads, a completed zero-deal Job, and randomized factories backing property generators
    - _Requirements: 19.3_
  - [x] 10.2 Write seeded endpoint tests
    - In `tests/test_api.py`, using `TestCase` + `APIClient`: health, status for each seeded state with full body assertions, result envelope and content for the five-deal and zero-deal jobs, jobs list envelope/order/filter, statistics values, cancel pending/in-progress with follow-up status check, remove with post-delete 404 checks; thread spawning mocked so tests stay synchronous
    - _Requirements: 19.1, 19.3, 3.1, 4.1, 5.1, 6.1, 6.3, 7.1, 7.4, 1.1_
  - [ ]* 10.4 Write jobs-list and statistics property tests
    - **Property 5: Jobs listing is ordered and status filters are exact subsets**
    - **Validates: Requirements 7.1, 7.2**
    - **Property 6: Statistics are model-based recomputations**
    - **Validates: Requirements 7.4, 7.5**
  - [x] 10.3 Write edge-case tests
    - Assert 400 for empty/whitespace/missing token and malformed JSON bodies with field-naming details; 404 for unknown job ids across status/result/cancel/remove and for malformed/injection-style identifiers; 409 for results of pending/in_progress jobs and for cancelling completed/failed/cancelled jobs; job transitions to `failed` with stored message when mocked HubSpot calls raise auth and transport errors; pagination 400s for non-integer params
    - _Requirements: 19.4, 2.2, 2.3, 18.3, 18.4, 3.2, 4.2, 4.3, 5.2, 5.3, 6.2, 7.3, 11.2, 11.4_

- [x] 11. Write documentation
  - [x] 11.1 Write README and API reference
    - Document prerequisites (Python, MySQL), env var setup from `.env.example`, migration and test commands, `runserver` on port 8000, and every `/api/v1/` endpoint with method, request/response examples, and error codes
    - _Requirements: 20.1, 20.2, 16.4_

- [x] 12. Final checkpoint - Ensure full test suite passes
  - Ensure all tests pass, ask the user if questions arise.

## Notes

- Tasks marked with `*` are optional and can be skipped for faster MVP; the assessment rubric rewards the test suites, so skipping them is discouraged here.
- Property sub-tasks each implement exactly one design property with `hypothesis` at `max_examples=100` and the tag comment `Feature: hubspot-deals-etl, Property {n}: {property text}`.
- Requirement references point at acceptance criteria numbering in `requirements.md`; property numbering follows `design.md` Correctness Properties.
- All extraction/client tests mock HubSpot HTTP with `unittest.mock`; no test performs network calls (Requirement 19.2).
- Checkpoints (7, 9, 12) run `python manage.py test tests` from the project root before proceeding.

## Task Dependency Graph

```json
{
  "waves": [
    { "id": 0, "tasks": ["1.1"] },
    { "id": 1, "tasks": ["2.1", "2.2", "3.1"] },
    { "id": 2, "tasks": ["2.3", "3.2", "4.1", "5.1"] },
    { "id": 3, "tasks": ["2.4", "3.3", "4.2", "5.2"] },
    { "id": 4, "tasks": ["4.3", "6.1", "8.1"] },
    { "id": 5, "tasks": ["6.2", "8.3"] },
    { "id": 6, "tasks": ["6.3", "8.5"] },
    { "id": 7, "tasks": ["7"] },
    { "id": 8, "tasks": ["8.2", "8.4", "8.6"] },
    { "id": 9, "tasks": ["8.7"] },
    { "id": 10, "tasks": ["9"] },
    { "id": 11, "tasks": ["10.1", "11.1"] },
    { "id": 12, "tasks": ["10.2", "10.4"] },
    { "id": 13, "tasks": ["10.3"] },
    { "id": 14, "tasks": ["12"] }
  ]
}
```
