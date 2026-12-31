# Requirements Document

## Introduction

This document specifies a Django REST API service ("HubSpot Deals ETL") that extracts Deal records from the HubSpot CRM API v3, stores them in MySQL via the Django ORM, and exposes a job-management API under `/api/v1/`. Extraction runs asynchronously as one background thread per job (no Celery, no Redis, no Docker). Each job persists its HubSpot pagination cursor after every page so an interrupted extraction can resume, and every extracted deal is stored both as typed columns and as the raw HubSpot properties JSON. The service is a Phase 3 build-from-scratch implementation: there is no existing scaffold, and the spec must support an automated test suite that extracts 5 mock deals end-to-end, passes seeded-data and edge-case tests, and keeps health checks and API documentation accessible.

## Glossary

- **HubSpot_Deals_ETL_Service**: The complete Django application delivered by this spec (project package `hubspot_deals_etl`, apps `jobs`, `api`, `extraction`, utilities under `utils`, tests under `tests`).
- **API_Service**: The DRF layer (views, serializers, URL routing) of the HubSpot_Deals_ETL_Service that serves `/api/v1/` endpoints.
- **Extraction_Service**: The component that orchestrates one extraction job in a background thread: it drives the HubSpot_Client, persists pages through the Data_Transformer, checkpoints cursors, and updates Job records.
- **HubSpot_Client**: The component responsible for all HTTP communication with `https://api.hubapi.com/crm/v3/objects/deals`, including bearer authentication, query parameters, rate-limit retries, and error classification.
- **Data_Transformer**: The pure-function component that converts a HubSpot deal payload (id plus properties dictionary) into field values for the Deal model, including the untouched copy in `raw_properties`.
- **Job_Manager**: The component that enforces the Job lifecycle states and state transitions on the Job model.
- **Health_Checker**: The component that reports service status and database connectivity for the health endpoint.
- **Pagination_Helper**: The component that produces the `{count, next, previous, results}` envelope for list endpoints from `limit`/`offset` query parameters.
- **Request_Validator**: The DRF serializer-based input validation for request bodies (notably the token field on scan start).
- **Logging_Module**: The Python `logging` configuration that writes structured entries to console and a log file.
- **Job**: A row in the `hubspot_jobs` table representing one extraction run, with a UUID primary key.
- **Deal**: A row in the `hubspot_deals` table representing one HubSpot deal extracted by a Job.
- **HubSpot pagination cursor**: The value of the `after` query parameter returned by HubSpot (`paging.next.after`) that identifies the next page of results.
- **Job states**: The allowed values of `Job.status`: `pending`, `in_progress`, `completed`, `failed`, `cancelled`.
- **Terminal job states**: The Job states `completed`, `failed`, and `cancelled`; a Job in a terminal state no longer transitions.
- **HubSpot_Deal_Properties**: The dictionary of property name to property value that HubSpot returns for a deal inside its `properties` field; the service requests `dealname`, `amount`, `dealstage`, `closedate`, `createdate`, `hubspot_owner_id`, and `pipeline`.
- **Access token**: The HubSpot private-app or OAuth bearer token supplied in the request body when starting a scan; stored on the Job record.

## Requirements

### Requirement 1: Health Check Endpoint

**User Story:** As an operations engineer, I want a health endpoint that reports service and database status, so that I can verify the service is running and connected to MySQL.

#### Acceptance Criteria

1. WHEN a GET request is sent to `/api/v1/health`, THE API_Service SHALL return HTTP 200 with a JSON body containing `"status": "ok"` when the Django process is running.
2. WHEN a GET request is sent to `/api/v1/health`, THE API_Service SHALL execute a database connectivity probe (for example `SELECT 1`) and include the probe outcome in the response body.
3. IF the database connectivity probe fails, THEN THE API_Service SHALL return HTTP 503 with a JSON body whose `status` field reports the degraded state and whose database check field reports the failure.
4. WHEN any API request is handled, THE API_Service SHALL respond without requiring authentication, because endpoint authentication is intentionally omitted.

### Requirement 2: Start Extraction Job

**User Story:** As a client of the service, I want to start a new HubSpot deals extraction job by supplying an access token, so that all deals reachable by that token are extracted asynchronously.

#### Acceptance Criteria

1. WHEN a POST request with a body containing a non-empty `hubspot_access_token` string is sent to `/api/v1/scan/start`, THE API_Service SHALL create a Job record with status `pending`, return HTTP 202 with a JSON body containing the new job's `job_id`, and start one background thread that runs the Extraction_Service for that Job.
2. WHEN a POST request is sent to `/api/v1/scan/start` with an empty, whitespace-only, or missing `hubspot_access_token`, THE API_Service SHALL return HTTP 400 with a JSON body that names the offending field.
3. IF the request body is malformed JSON or is not a JSON object, THEN THE API_Service SHALL return HTTP 400 with validation details describing the malformation.
4. WHEN a POST request is sent to `/api/v1/scan/start` while another Job using the same token is already `in_progress`, THE API_Service SHALL create a new independent Job and return HTTP 202 with the new `job_id`, because duplicate starts are permitted.
5. WHEN a Job is created, THE API_Service SHALL store the supplied access token on the Job record's `hubspot_access_token` field and set `start_time` to the creation time.

### Requirement 3: Job Status Endpoint

**User Story:** As a client of the service, I want to query the current status of a job, so that I can poll extraction progress.

#### Acceptance Criteria

1. WHEN a GET request is sent to `/api/v1/scan/status/<job_id>` for an existing Job, THE API_Service SHALL return HTTP 200 with a JSON body containing the Job's `job_id`, `status`, `record_count`, `start_time`, `end_time`, and `error_message`.
2. WHEN a GET request is sent to `/api/v1/scan/status/<job_id>` where no Job with that identifier exists, THE API_Service SHALL return HTTP 404 with a JSON body stating that the job was not found.
3. WHEN the Extraction_Service updates a Job's progress, THE API_Service SHALL report the updated `status` and `record_count` on the next status request without restarting the Django process.

### Requirement 4: Extraction Result Endpoint

**User Story:** As a client of the service, I want to retrieve the deals extracted by a completed job, so that I can consume the extracted data.

#### Acceptance Criteria

1. WHEN a GET request is sent to `/api/v1/scan/result/<job_id>` for a Job in the `completed` state, THE API_Service SHALL return HTTP 200 with a paginated envelope containing `count`, `next`, `previous`, and `results`, where `results` is a list of serialized Deal records belonging to that Job.
2. WHEN a GET request is sent to `/api/v1/scan/result/<job_id>` for a Job whose status is `pending` or `in_progress`, THE API_Service SHALL return HTTP 409 with a JSON body stating that results are unavailable until the job completes.
3. WHEN a GET request is sent to `/api/v1/scan/result/<job_id>` where no Job with that identifier exists, THE API_Service SHALL return HTTP 404.
4. WHEN a serialized Deal is returned in `results`, THE API_Service SHALL include the fields `hubspot_deal_id`, `dealname`, `amount`, `dealstage`, `closedate`, `createdate`, `hubspot_owner_id`, `pipeline`, and `raw_properties`.

### Requirement 5: Cancel Job Endpoint

**User Story:** As a client of the service, I want to cancel a pending or in-progress job, so that I can stop extraction work that is no longer needed.

#### Acceptance Criteria

1. WHEN a POST request is sent to `/api/v1/scan/cancel/<job_id>` for a Job whose status is `pending` or `in_progress`, THE API_Service SHALL set the Job's status to `cancelled` and return HTTP 200 with a JSON body confirming the cancellation.
2. WHEN a POST request is sent to `/api/v1/scan/cancel/<job_id>` for a Job in a terminal state other than `cancelled`, THE API_Service SHALL return HTTP 409 with a JSON body stating that the Job cannot be cancelled in its current state.
3. WHEN a POST request is sent to `/api/v1/scan/cancel/<job_id>` where no Job with that identifier exists, THE API_Service SHALL return HTTP 404.
4. WHEN a running Extraction_Service observes that its Job has reached the `cancelled` state, THE Extraction_Service SHALL stop fetching further HubSpot pages and exit its background thread without overwriting the `cancelled` status.

### Requirement 6: Remove Job Endpoint

**User Story:** As a client of the service, I want to delete a job together with its extracted data, so that I can clean up completed or abandoned runs.

#### Acceptance Criteria

1. WHEN a DELETE request is sent to `/api/v1/scan/remove/<job_id>` for an existing Job, THE API_Service SHALL delete the Job row and all Deal rows belonging to that Job, and return HTTP 204 with an empty body.
2. WHEN a DELETE request is sent to `/api/v1/scan/remove/<job_id>` where no Job with that identifier exists, THE API_Service SHALL return HTTP 404.
3. WHEN a Job has been removed, subsequent requests to `/api/v1/scan/status/<job_id>` and `/api/v1/scan/result/<job_id>` for that identifier SHALL return HTTP 404.

### Requirement 7: Jobs Listing and Statistics Endpoints

**User Story:** As an operator of the service, I want to list all jobs and view aggregate statistics, so that I can monitor extraction history at a glance.

#### Acceptance Criteria

1. WHEN a GET request is sent to `/api/v1/jobs/jobs`, THE API_Service SHALL return HTTP 200 with a paginated envelope `count`, `next`, `previous`, `results` containing serialized Jobs ordered by `start_time` newest first.
2. WHEN a GET request is sent to `/api/v1/jobs/jobs?status=<value>` where `<value>` is one of the Job states, THE API_Service SHALL return only Jobs whose status equals `<value>`.
3. WHEN a GET request is sent to `/api/v1/jobs/jobs?status=<value>` where `<value>` is not a Job state, THE API_Service SHALL return HTTP 400 with a validation message naming the allowed values.
4. WHEN a GET request is sent to `/api/v1/jobs/statistics`, THE API_Service SHALL return HTTP 200 with a JSON body containing `total_jobs`, `completed_jobs`, `failed_jobs`, and `average_duration_seconds`, where `average_duration_seconds` is the mean of `end_time` minus `start_time` over Jobs that have both timestamps.
5. WHEN there are zero Jobs with both `start_time` and `end_time` set, THE API_Service SHALL report `average_duration_seconds` as 0 rather than raising a division error.

### Requirement 8: Pagination Envelope

**User Story:** As a client of the service, I want consistent pagination on list endpoints, so that I can page through arbitrarily large result sets.

#### Acceptance Criteria

1. WHEN a GET request includes the query parameters `limit` and `offset` on `/api/v1/scan/result/<job_id>` or `/api/v1/jobs/jobs`, THE API_Service SHALL return exactly the items whose zero-based position falls in `[offset, offset + limit)` of the full ordered result set, capped by the size of the result set.
2. WHEN a paginated response is produced, THE Pagination_Helper SHALL set `count` to the total number of items in the full result set, independent of `limit` and `offset`.
3. WHEN the requested window excludes further items after it, THE Pagination_Helper SHALL provide a `next` URL advancing `offset` by `limit`; WHEN no further items exist after the window, THE Pagination_Helper SHALL set `next` to null.
4. WHEN the requested window begins after offset 0, THE Pagination_Helper SHALL provide a `previous` URL stepping `offset` back by `limit` without going below 0; WHEN the window begins at offset 0, THE Pagination_Helper SHALL set `previous` to null.
5. WHEN `limit` or `offset` is omitted from a request, THE Pagination_Helper SHALL apply the defaults `limit=20` and `offset=0`.

### Requirement 9: HubSpot API Client

**User Story:** As the extraction pipeline, I want a client for the HubSpot deals endpoint, so that deals are fetched with correct authentication, parameters, and pagination.

#### Acceptance Criteria

1. WHEN the HubSpot_Client requests a page of deals, THE HubSpot_Client SHALL send `GET https://api.hubapi.com/crm/v3/objects/deals` with header `Authorization: Bearer <access token>` and query parameters `limit` (at most 100) and `after` (the current HubSpot pagination cursor, when one exists).
2. WHEN the HubSpot_Client requests a page of deals, THE HubSpot_Client SHALL request the properties `dealname`, `amount`, `dealstage`, `closedate`, `createdate`, `hubspot_owner_id`, and `pipeline`.
3. WHEN HubSpot returns a page containing a paging cursor in `paging.next.after`, THE HubSpot_Client SHALL expose that cursor as the next HubSpot pagination cursor; WHEN the response contains no `paging.next` element, THE HubSpot_Client SHALL report that the final page was reached.
4. WHEN the HubSpot_Client receives a page, THE HubSpot_Client SHALL return the page's deal list (each item's `id` and HubSpot_Deal_Properties) together with the next cursor, without modifying the deal payloads.

### Requirement 10: Rate Limit and Retry Handling

**User Story:** As the extraction pipeline, I want bounded retry behavior for transient HubSpot failures, so that extraction survives throttling and brief server errors.

#### Acceptance Criteria

1. WHEN the HubSpot_Client receives HTTP 429 from HubSpot, THE HubSpot_Client SHALL retry the same request after a sleep-based backoff delay, performing at most 3 retries before surfacing the failure.
2. WHEN the HubSpot_Client receives an HTTP status in the 5xx range, THE HubSpot_Client SHALL retry the same request with backoff, performing at most 3 retries before surfacing the failure.
3. WHEN a retry succeeds after one or more 429 or 5xx responses, THE HubSpot_Client SHALL return the successful page and continue extraction without marking the Job as failed.
4. WHEN the HubSpot_Client exhausts retries for 429 or 5xx responses, THE HubSpot_Client SHALL raise a typed external-service error carrying the final HTTP status code.

### Requirement 11: HubSpot Error Classification

**User Story:** As the extraction pipeline, I want unambiguous classification of HubSpot failures, so that jobs fail with actionable error messages.

#### Acceptance Criteria

1. WHEN the HubSpot_Client receives HTTP 401 or HTTP 403 from HubSpot, THE HubSpot_Client SHALL raise an authentication error without retrying, because the token is invalid or lacks scopes.
2. WHEN the Extraction_Service encounters an authentication error from the HubSpot_Client, THE Extraction_Service SHALL set the Job status to `failed` and store an error message identifying the token as invalid or unauthorized.
3. WHEN the Extraction_Service encounters any unexpected exception during extraction, THE Extraction_Service SHALL set the Job status to `failed`, store the exception's message in `error_message`, record `end_time`, and terminate the background thread cleanly.
4. WHEN the HubSpot API is unreachable (connection error or timeout) during extraction, THE Extraction_Service SHALL treat the condition as a failure per criterion 11.3 after retries are exhausted.

### Requirement 12: Deal Data Transformation

**User Story:** As the data pipeline, I want each HubSpot deal payload mapped to typed Deal columns plus the untouched properties, so that query results are both convenient and lossless.

#### Acceptance Criteria

1. WHEN the Data_Transformer receives a HubSpot deal payload with `id` and HubSpot_Deal_Properties, THE Data_Transformer SHALL produce field values for `hubspot_deal_id` (from `id`), `dealname`, `amount` (decimal), `dealstage`, `closedate` (date), `createdate` (datetime), `hubspot_owner_id`, and `pipeline` taken from the matching property keys.
2. WHEN the Data_Transformer stores a Deal, THE Data_Transformer SHALL write the complete, unmodified HubSpot_Deal_Properties dictionary into `raw_properties`.
3. WHEN a requested property is absent, empty, or null in the HubSpot_Deal_Properties, THE Data_Transformer SHALL store null in the corresponding nullable Deal field rather than raising an error.
4. WHEN a property value cannot be converted to the target column type (for example a non-numeric `amount`), THE Data_Transformer SHALL store null in the typed column while preserving the original value in `raw_properties`.
5. WHEN the Data_Transformer receives the same HubSpot deal payload twice within one Job, THE Data_Transformer SHALL produce identical field values both times.

### Requirement 13: Extraction Execution and Checkpointing

**User Story:** As the data pipeline, I want page-by-page extraction with cursor checkpoints, so that progress is durable and resumable.

#### Acceptance Criteria

1. WHEN a Job's background thread begins running, THE Extraction_Service SHALL transition the Job status from `pending` to `in_progress`.
2. WHEN the Extraction_Service finishes persisting a page of deals, THE Extraction_Service SHALL write the page's next HubSpot pagination cursor into the Job's `checkpoint_cursor` before requesting the following page.
3. WHEN the Extraction_Service persists deals, THE Extraction_Service SHALL bulk-create Deal rows for the page, set each Deal's `_scan_id` to the Job's identifier and `_tenant_id` to the Job's `_tenant_id`, and update the Job's `record_count` to the total number of Deal rows stored for the Job so far.
4. WHEN HubSpot reports that the final page was reached, THE Extraction_Service SHALL set the Job status to `completed`, set `end_time`, and record the final `record_count`.
5. WHEN extraction resumes for a Job whose status is `pending` or `in_progress` and whose `checkpoint_cursor` is non-null, THE Extraction_Service SHALL begin fetching at that saved cursor instead of restarting from the beginning.
6. WHEN the same set of HubSpot pages is fetched in one uninterrupted run, THE Extraction_Service SHALL leave the Job's set of stored `hubspot_deal_id` values equal to the set produced by a run interrupted and resumed at any page boundary.

### Requirement 14: Job Lifecycle

**User Story:** As the maintainer of the service, I want a constrained job state machine, so that status values and transitions are predictable to clients.

#### Acceptance Criteria

1. WHEN a Job is created by the start endpoint, THE Job_Manager SHALL assign status `pending`.
2. WHILE a Job's extraction thread is fetching from HubSpot, THE Job_Manager SHALL keep the Job in status `in_progress`.
3. WHEN an extraction finishes, THE Job_Manager SHALL move the Job from `in_progress` to exactly one of `completed` or `failed`.
4. WHEN a Job has reached a terminal state, THE Job_Manager SHALL reject any further status transition except deletion of the Job.
5. WHEN a Job transitions to `completed` or `failed`, THE Job_Manager SHALL record `end_time` at the transition time.

### Requirement 15: Data Model and Storage

**User Story:** As the data layer of the service, I want the Job and Deal tables with the specified columns and indexes, so that queries used by the endpoints stay fast and relationships are enforced.

#### Acceptance Criteria

1. THE jobs application SHALL define the Job model mapping to table `hubspot_jobs` with a UUID primary key `id`, `hubspot_access_token` (character field), `status` (character field limited to the Job states with default `pending`), `start_time` (datetime set on creation), `end_time` (nullable datetime), `record_count` (integer default 0), `error_message` (nullable text), `checkpoint_cursor` (nullable character field), and `_tenant_id` (character field with default `default`).
2. THE jobs application SHALL define the Deal model mapping to table `hubspot_deals` with a UUID primary key `id`, `job` (foreign key to Job with cascade delete), `hubspot_deal_id` (character field), `dealname` (nullable character field), `amount` (nullable decimal field), `dealstage` (nullable character field), `closedate` (nullable date field), `createdate` (nullable datetime field), `hubspot_owner_id` (nullable character field), `pipeline` (nullable character field), `raw_properties` (JSON field), `_extracted_at` (datetime set on creation), `_scan_id` (character field equal to the Job's identifier), and `_tenant_id` (character field default `default`).
3. WHEN migrations are generated, THE jobs application SHALL create database indexes on `hubspot_jobs.status`, `hubspot_jobs.start_time`, `hubspot_deals.job_id`, `hubspot_deals.hubspot_deal_id`, and `hubspot_deals._scan_id`.
4. WHEN a Job row is deleted, the database SHALL delete all Deal rows referencing that Job through cascade behavior on the foreign key.
5. THE jobs application SHALL use Django migrations (not raw SQL) to create and alter the `hubspot_jobs` and `hubspot_deals` tables on MySQL 8.0+.

### Requirement 16: Configuration Management

**User Story:** As a deployer of the service, I want environment-driven configuration, so that no secret is stored in code and environments differ only by configuration.

#### Acceptance Criteria

1. THE HubSpot_Deals_ETL_Service SHALL read database settings (name, user, password, host, port) and `SECRET_KEY` from environment variables loaded from a `.env` file via `django-environ` or `python-decouple`.
2. THE HubSpot_Deals_ETL_Service SHALL ship a `.env.example` listing every environment variable with a safe placeholder value and no real secret.
3. THE HubSpot_Deals_ETL_Service SHALL ship a `requirements.txt` with pinned dependency versions covering Django, Django REST Framework, the MySQL driver, the HTTP client used by the HubSpot_Client, and the environment loader.
4. WHEN the service runs, THE HubSpot_Deals_ETL_Service SHALL serve on port 8000 using the Django development entry point (`manage.py runserver`).

### Requirement 17: Logging

**User Story:** As a maintainer of the service, I want structured logs to console and file, so that extraction failures can be diagnosed after the fact.

#### Acceptance Criteria

1. WHEN the Logging_Module is configured at service startup, THE Logging_Module SHALL write log records to both the console and a log file on disk.
2. WHEN the Extraction_Service processes a page, THE Extraction_Service SHALL emit a log record containing the Job identifier, page cursor, and number of deals stored in the page.
3. WHEN a Job transitions to `failed`, THE Extraction_Service SHALL emit a log record at error level containing the Job identifier and the stored error message.

### Requirement 18: Validation and Input Hardening

**User Story:** As the API layer, I want DRF serializer validation on all request inputs, so that malformed input never reaches the data or extraction layers.

#### Acceptance Criteria

1. WHEN any request body is accepted by the API_Service, THE Request_Validator SHALL validate the body through a DRF serializer before the view acts on it.
2. WHEN validation fails, THE API_Service SHALL return HTTP 400 with a JSON body whose error details identify the failing field or the parse error.
3. WHEN a `job_id` path parameter contains characters outside the UUID format, THE API_Service SHALL return HTTP 404, treating the identifier as nonexistent rather than raising an unhandled error.
4. WHEN query parameters `limit` or `offset` are supplied as non-integer values, THE API_Service SHALL return HTTP 400 with a validation message naming the parameter.

### Requirement 19: Test Suite

**User Story:** As the assessment grader, I want an automated test suite with seeded data and mocked HubSpot responses, so that the service can be verified without live credentials.

#### Acceptance Criteria

1. WHEN the test suite runs, THE HubSpot_Deals_ETL_Service SHALL execute tests written with Django `TestCase` and DRF `APIClient`, including seeded-data tests covering every endpoint listed in Requirements 1 through 7.
2. WHEN tests exercise HubSpot interaction, THE test suite SHALL mock the HubSpot_Client's HTTP layer with `unittest.mock` and SHALL NOT perform real network calls.
3. WHEN seeded-data tests run, THE test suite SHALL include Jobs in each of the states `pending`, `in_progress`, `completed`, `failed`, and `cancelled`, plus Deal fixtures including a Job with five deals and a Job with zero deals.
4. WHEN edge-case tests run, THE test suite SHALL assert HTTP 400 for an empty token and malformed body, HTTP 404 for nonexistent job identifiers on status, result, cancel, and remove, HTTP 409 for results of an incomplete Job and for cancelling a terminal Job, and the Job's transition to `failed` when mocked HubSpot calls raise errors.
5. WHEN a test starts an extraction against mocked HubSpot pages totaling five deals, THE test suite SHALL assert that the Job reaches `completed` with `record_count` equal to 5 and that the result endpoint returns exactly those five deals.

### Requirement 20: Documentation

**User Story:** As a new developer on the project, I want a README describing setup, configuration, and the API, so that I can run and exercise the service without reading the source.

#### Acceptance Criteria

1. THE HubSpot_Deals_ETL_Service SHALL include a `README.md` documenting Python and MySQL prerequisites, environment variable setup from `.env.example`, migration commands, and the command to run the service on port 8000.
2. THE HubSpot_Deals_ETL_Service SHALL document every `/api/v1/` endpoint in the README with method, request shape, example response, and error codes, so the API reference is accessible without a running Swagger service.
