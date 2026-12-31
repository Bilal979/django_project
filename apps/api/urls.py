"""URL routing for the /api/v1/ API surface."""

from django.urls import path

from apps.api.views.health import health_check
from apps.api.views.jobs import jobs_list, jobs_statistics
from apps.api.views.scan import (
    cancel_scan,
    remove_scan,
    scan_result,
    scan_status,
    start_scan,
)

urlpatterns = [
    # Health
    path('health/', health_check, name='health_check'),

    # Scan operations
    path('scan/start/', start_scan, name='scan_start'),
    path('scan/status/<uuid:job_id>/', scan_status, name='scan_status'),
    path('scan/result/<uuid:job_id>/', scan_result, name='scan_result'),
    path('scan/cancel/<uuid:job_id>/', cancel_scan, name='scan_cancel'),
    path('scan/remove/<uuid:job_id>/', remove_scan, name='scan_remove'),

    # Job management
    path('jobs/jobs/', jobs_list, name='jobs_list'),
    path('jobs/statistics/', jobs_statistics, name='jobs_statistics'),
]
