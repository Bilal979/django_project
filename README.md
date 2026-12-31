# HubSpot Deals ETL Service

A Django REST API service that extracts Deal records from the HubSpot CRM API v3, stores them in MySQL, and exposes a job-management REST API.

---

## Prerequisites

- Python 3.11+
- MySQL 8.0+
- pip

---

## Setup

### 1. Clone and install dependencies

```bash
git clone <repo-url>
cd django_project
pip install -r requirements.txt
```

### 2. Configure environment

Copy `.env.example` to `.env` and fill in your values:

```bash
cp .env.example .env   # Linux/macOS
copy .env.example .env  # Windows PowerShell
```

Required variables:

| Variable | Description | Example |
|---|---|---|
| `SECRET_KEY` | Django secret key | `your-secret-key-here` |
| `DEBUG` | Debug mode | `True` |
| `LOG_LEVEL` | Logging level | `INFO` |
| `DB_ENGINE` | Database engine | `mysql` or `sqlite` |
| `DB_NAME` | MySQL database name | `hubspot_etl` |
| `DB_USER` | MySQL username | `root` |
| `DB_PASSWORD` | MySQL password | `yourpassword` |
| `DB_HOST` | MySQL host | `localhost` |
| `DB_PORT` | MySQL port | `3306` |
| `HUBSPOT_API_BASE_URL` | HubSpot API base URL | `https://api.hubapi.com` |

> For running tests without MySQL, set `DB_ENGINE=sqlite`.

### 3. Create the database (MySQL)

```sql
CREATE DATABASE hubspot_etl CHARACTER SET utf8mb4 COLLATE utf8mb4_unicode_ci;
```

### 4. Run migrations

```bash
python manage.py migrate
```

### 5. Start the development server

```bash
python manage.py runserver 8000
```

The API will be available at `http://localhost:8000/api/v1/`

---

## API Documentation (Swagger UI)

Once the server is running, interactive API documentation is available at:

| URL | Description |
|---|---|
| `http://localhost:8000/api/docs/` | Swagger UI — try endpoints directly in the browser |
| `http://localhost:8000/api/redoc/` | ReDoc — clean read-only reference |
| `http://localhost:8000/api/schema/` | Raw OpenAPI 3.0 schema (JSON/YAML) |

The schema is auto-generated from the view code and kept in sync automatically.

---

## Running Tests

```bash
# Linux/macOS
DB_ENGINE=sqlite python manage.py test tests --verbosity=2

# Windows PowerShell
$env:DB_ENGINE="sqlite"; python manage.py test tests --verbosity=2
```

> `DB_ENGINE=sqlite` is also set automatically when you run `python manage.py test`, so the above is only needed if you run tests some other way.

---

## API Reference

Base URL: `http://localhost:8000/api/v1`

---

### Health Check

**`GET /api/v1/health/`**

Returns the service and database health status.

**Response 200 OK:**
```json
{
  "status": "ok",
  "database": "ok"
}
```

**Response 503 Service Unavailable:**
```json
{
  "status": "unhealthy",
  "database": "error",
  "detail": "..."
}
```

---

### Start Extraction

**`POST /api/v1/scan/start/`**

Starts a new HubSpot deals extraction job.

**Request body:**
```json
{
  "hubspot_access_token": "pat-na1-xxxxxxxx-xxxx-xxxx-xxxx-xxxxxxxxxxxx"
}
```

**Response 202 Accepted:**
```json
{
  "job_id": "550e8400-e29b-41d4-a716-446655440000",
  "status": "pending",
  "message": "Extraction job started."
}
```

**Response 400 Bad Request** (missing or blank token):
```json
{
  "hubspot_access_token": ["This field may not be blank."]
}
```

---

### Get Job Status

**`GET /api/v1/scan/status/<job_id>/`**

Returns the current status and metadata of an extraction job.

**Response 200 OK:**
```json
{
  "job_id": "550e8400-e29b-41d4-a716-446655440000",
  "id": "550e8400-e29b-41d4-a716-446655440000",
  "status": "completed",
  "start_time": "2024-01-15T10:00:00Z",
  "end_time": "2024-01-15T10:05:00Z",
  "record_count": 42,
  "error_message": null,
  "checkpoint_cursor": null,
  "_tenant_id": "default"
}
```

**Response 404 Not Found:** Job ID does not exist.

---

### Get Extraction Results

**`GET /api/v1/scan/result/<job_id>/?limit=20&offset=0`**

Returns paginated deal records for a completed job.

**Query parameters:**
- `limit` (optional, default 20, max 500): records per page
- `offset` (optional, default 0): starting record index

**Response 200 OK:**
```json
{
  "count": 42,
  "next": "http://localhost:8000/api/v1/scan/result/<job_id>/?limit=20&offset=20",
  "previous": null,
  "results": [
    {
      "hubspot_deal_id": "12345",
      "dealname": "Big Deal",
      "amount": "50000.00",
      "dealstage": "closedwon",
      "closedate": "2024-03-15",
      "createdate": "2024-01-10T08:00:00Z",
      "hubspot_owner_id": "owner_1",
      "pipeline": "default",
      "raw_properties": {...}
    }
  ]
}
```

**Response 404:** Job not found.
**Response 409 Conflict:** Job is not completed yet.

---

### Cancel Job

**`POST /api/v1/scan/cancel/<job_id>/`**

Cancels a pending or in-progress job.

**Response 200 OK:**
```json
{
  "message": "Job cancelled successfully.",
  "job_id": "550e8400-e29b-41d4-a716-446655440000",
  "status": "cancelled"
}
```

**Response 404:** Job not found.
**Response 409 Conflict:** Job is already in a terminal state (completed, failed, or cancelled).

---

### Remove Job

**`DELETE /api/v1/scan/remove/<job_id>/`**

Deletes the job and all associated deal records.

**Response 204 No Content:** Successfully deleted.
**Response 404:** Job not found.

---

### List Jobs

**`GET /api/v1/jobs/jobs/?status=completed&limit=20&offset=0`**

Lists all extraction jobs ordered by newest first.

**Query parameters:**
- `status` (optional): filter by status (`pending`, `in_progress`, `completed`, `failed`, `cancelled`)
- `limit` (optional, default 20): records per page
- `offset` (optional, default 0): starting index

**Response 200 OK:**
```json
{
  "count": 10,
  "next": null,
  "previous": null,
  "results": [
    {
      "job_id": "...",
      "status": "completed",
      "start_time": "2024-01-15T10:00:00Z",
      "end_time": "2024-01-15T10:05:00Z",
      "record_count": 42,
      ...
    }
  ]
}
```

---

### Job Statistics

**`GET /api/v1/jobs/statistics/`**

Returns aggregated statistics across all jobs.

**Response 200 OK:**
```json
{
  "total_jobs": 15,
  "completed_jobs": 10,
  "failed_jobs": 2,
  "average_duration_seconds": 287.5
}
```

---

## Project Structure

```
hubspot_deals_etl/      Django project package (settings, urls, wsgi)
apps/
  jobs/                 Job & Deal models, migrations, admin
  api/                  DRF views, serializers, URL routing
  extraction/           HubSpot client, extraction service, data transformer
utils/                  Shared exceptions and pagination helper
tests/                  Test suite
  fixtures/             Seed data factories
logs/                   Log files (auto-created)
```

---

## Admin Interface

Access the Django admin at `http://localhost:8000/admin/` after creating a superuser:

```bash
python manage.py createsuperuser
```

---

## Notes

- HubSpot rate limit: 150 requests / 10 seconds. The client retries up to 3 times with exponential backoff.
- Access tokens are stored in the database — use a dedicated test account for development.
- Never commit your `.env` file or HubSpot access tokens to version control.
