import logging
from rest_framework.views import exception_handler as drf_exception_handler
from rest_framework.response import Response
from rest_framework import status

logger = logging.getLogger(__name__)


def custom_exception_handler(exc, context):
    """
    Custom DRF exception handler.
    - Passes all DRF exceptions through the default handler (which returns JSON).
    - Catches unexpected non-DRF exceptions and returns a structured 500 JSON response.
    """
    # Let DRF handle its own exceptions first (ValidationError, NotFound, etc.)
    response = drf_exception_handler(exc, context)

    if response is not None:
        # Wrap DRF errors in a consistent structure if not already
        if not isinstance(response.data, dict):
            response.data = {'error': response.data}
        return response

    # Non-DRF exception — log and return 500
    logger.error(
        "Unhandled exception in view %s: %s",
        context.get('view', 'unknown'),
        str(exc),
        exc_info=True,
    )
    return Response(
        {
            'error': 'Internal server error.',
            'detail': 'An unexpected error occurred. Please try again later.',
        },
        status=status.HTTP_500_INTERNAL_SERVER_ERROR,
    )
