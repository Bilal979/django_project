import logging
from django.db.models import Count
from rest_framework.decorators import api_view
from rest_framework.response import Response
from rest_framework import status

from apps.jobs.models import Job
from apps.api.serializers import JobSerializer, JobListQuerySerializer
from utils.pagination import paginate

logger = logging.getLogger(__name__)


@api_view(['GET'])
def jobs_list(request):
    """
    GET /api/v1/jobs/jobs?status=completed&limit=20&offset=0

    Lists all jobs ordered by -start_time.
    Optional status filter.
    Returns paginated envelope.
    """
    # Validate query params
    query_serializer = JobListQuerySerializer(data=request.query_params)
    if not query_serializer.is_valid():
        return Response(query_serializer.errors, status=status.HTTP_400_BAD_REQUEST)

    params = query_serializer.validated_data
    status_filter = params.get('status')

    queryset = Job.objects.all().order_by('-start_time')
    if status_filter:
        queryset = queryset.filter(status=status_filter)

    return Response(
        paginate(request, queryset, JobSerializer),
        status=status.HTTP_200_OK,
    )


@api_view(['GET'])
def jobs_statistics(request):
    """
    GET /api/v1/jobs/statistics

    Returns aggregated stats across all jobs:
    - total_jobs
    - completed_jobs
    - failed_jobs
    - average_duration_seconds (mean end_time - start_time over jobs with
      both timestamps; 0 when none)
    """
    total = Job.objects.count()
    status_counts = dict(
        Job.objects.values_list('status')
                   .annotate(count=Count('id'))
                   .values_list('status', 'count')
    )

    completed_count = status_counts.get(Job.STATUS_COMPLETED, 0)
    failed_count = status_counts.get(Job.STATUS_FAILED, 0)

    # Mean duration over every Job that has both timestamps
    # (Requirement 7.4); 0 when no such Job exists (Requirement 7.5).
    timed = Job.objects.filter(
        start_time__isnull=False,
        end_time__isnull=False,
    ).only('start_time', 'end_time')

    durations = [
        (job.end_time - job.start_time).total_seconds()
        for job in timed
        if job.start_time and job.end_time
    ]
    avg_duration_seconds = (sum(durations) / len(durations)) if durations else 0

    return Response(
        {
            "total_jobs": total,
            "completed_jobs": completed_count,
            "failed_jobs": failed_count,
            "average_duration_seconds": avg_duration_seconds,
        },
        status=status.HTTP_200_OK,
    )
