"""Custom exception hierarchy for the HubSpot Deals ETL service."""


class ServiceException(Exception):
    """Base exception for all service errors."""

    def __init__(self, message, details=None):
        self.message = message
        self.details = details or {}
        super().__init__(self.message)


class ValidationError(ServiceException):
    """Raised when input validation fails."""

    pass


class HubSpotAuthError(ServiceException):
    """Raised when HubSpot returns 401 or 403 — invalid or expired token."""

    pass


class ExternalServiceError(ServiceException):
    """Raised when HubSpot API calls fail after retries or on connection errors."""

    def __init__(self, message, status_code=None, details=None):
        self.status_code = status_code
        super().__init__(message, details=details)


class JobStateError(ServiceException):
    """Raised when an invalid job state transition is attempted."""

    pass
