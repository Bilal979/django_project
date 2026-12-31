import logging
import uuid as uuid_mod

from django.http import Http404
from django.shortcuts import get_object_or_404
from rest_framework.decorators import api_view
from rest_framework.response import Response
from rest_framework import status

from apps.jobs.models import Job, Deal, transition, TERMINAL_STATES
from apps.api.serializers import StartScanSerializer, JobSerializer, DealSerializer
from apps.extraction.extraction_service import ExtractionService
from utils.pagination import paginate
from utils.exceptions import JobStateError

logger = logging.getLogger(__name__)


def _get_job_or_404(job_id):
    """Fetch a job by UUID pk or raise Http404.

    Malformed / injection-style identifiers are treated as nonexistent
    (Requirement 18.3) instead of reaching the database layer, where a
    non-UUID value would raise an unhandled error.
    """
    try:
        uuid_mod.UUID(str(job_id))
    except (ValueError, AttributeError, TypeError):
        raise Http404("Job with the given identifier does not exist.")
    return get_object_or_404(Job, id=job_id)


@api_view(['POST'])
def start_scan(request):
    """
    POST /api/v1/scan/start
    Body: {"hubspot_access_token": "..."}

    Creates a new extraction job and spawns the background thread.
    Returns 202 Accepted with job_id.
    Returns 400 if token is missing or blank.
    """
    serializer = StartScanSerializer(data=request.data)
    if not serializer.is_valid():
        return Response(serializer.errors, status=status.HTTP_400_BAD_REQUEST)

    token = serializer.validated_data['hubspot_access_token']

    job = Job.objects.create(
        hubspot_access_token=token,
        status=Job.STATUS_PENDING,
    )
    logger.info("Created job %s for extraction", job.id)

    service = ExtractionService(job_id=job.id)
    service.start_async()

    return Response(
        {
            "job_id": str(job.id),
            "status": job.status,
            "message": "Extraction job started.",
        },
        status=status.HTTP_202_ACCEPTED,
    )


@api_view(['GET'])
def scan_status(request, job_id):
    """
    GET /api/v1/scan/status/<job_id>
    Returns current status and metadata for the job.
    Returns 404 if job_id does not exist.
    """
    job = _get_job_or_404(job_id)
    serializer = JobSerializer(job)
    return Response(serializer.data, status=status.HTTP_200_OK)


@api_view(['GET'])
def scan_result(request, job_id):
    """
    GET /api/v1/scan/result/<job_id>?limit=20&offset=0
    Returns paginated deal records for a completed job.
    Returns 404 if job not found.
    Returns 409 if job is not completed.
    """
    job = _get_job_or_404(job_id)

    if job.status != Job.STATUS_COMPLETED:
        return Response(
            {
                "error": "Job results not available.",
                "detail": f"Job is in '{job.status}' state. Results are only available for completed jobs.",
                "job_status": job.status,
            },
            status=status.HTTP_409_CONFLICT,
        )

    queryset = Deal.objects.filter(job=job).order_by('_extracted_at')
    return Response(
        paginate(request, queryset, DealSerializer),
        status=status.HTTP_200_OK,
    )


@api_view(['POST'])
def cancel_scan(request, job_id):
    """
    POST /api/v1/scan/cancel/<job_id>
    Cancels a pending or in-progress job.
    Returns 200 with confirmation.
    Returns 404 if job not found.
    Returns 409 if job is already in a terminal state.
    """
    job = _get_job_or_404(job_id)

    if job.status in TERMINAL_STATES:
        return Response(
            {
                "error": "Job cannot be cancelled.",
                "detail": f"Job is already in terminal state '{job.status}'.",
                "job_status": job.status,
            },
            status=status.HTTP_409_CONFLICT,
        )

    try:
        transition(job, Job.STATUS_CANCELLED)
        logger.info("Job %s cancelled via API", job_id)
    except JobStateError as exc:
        return Response(
            {"error": "Job cannot be cancelled.", "detail": exc.message},
            status=status.HTTP_409_CONFLICT,
        )

    return Response(
        {
            "message": "Job cancelled successfully.",
            "job_id": str(job.id),
            "status": job.status,
        },
        status=status.HTTP_200_OK,
    )


@api_view(['DELETE'])
def remove_scan(request, job_id):
    """
    DELETE /api/v1/scan/remove/<job_id>
    Deletes the job and all associated deal records (cascade).
    Returns 204 No Content on success.
    Returns 404 if job not found.
    """
    job = _get_job_or_404(job_id)
    job.delete()
    logger.info("Job %s and all deals deleted via API", job_id)
    return Response(status=status.HTTP_204_NO_CONTENT)
