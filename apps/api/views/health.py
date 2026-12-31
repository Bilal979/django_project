import logging
from django.db import connection
from rest_framework.decorators import api_view
from rest_framework.response import Response
from rest_framework import status

logger = logging.getLogger(__name__)


@api_view(['GET'])
def health_check(request):
    """
    GET /api/v1/health

    Returns 200 with {"status": "ok", "database": "ok"} when healthy.
    Returns 503 with {"status": "unhealthy", "database": "error", "detail": "..."} when DB is unreachable.
    """
    db_status = "ok"
    db_detail = None

    try:
        with connection.cursor() as cursor:
            cursor.execute("SELECT 1")
    except Exception as exc:
        db_status = "error"
        db_detail = str(exc)
        logger.error("Health check: database probe failed: %s", exc)

    if db_status == "ok":
        body = {
            "status": "ok",
            "database": "ok",
        }
        http_status = status.HTTP_200_OK
    else:
        body = {
            "status": "unhealthy",
            "database": "error",
            "detail": db_detail,
        }
        http_status = status.HTTP_503_SERVICE_UNAVAILABLE

    return Response(body, status=http_status)
