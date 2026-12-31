"""Unit tests for the shared exception hierarchy (utils.exceptions)."""

from django.test import SimpleTestCase

from utils.exceptions import (
    ExternalServiceError,
    HubSpotAuthError,
    JobStateError,
    ServiceException,
    ValidationError,
)


class ExceptionHierarchyTests(SimpleTestCase):
    """Example assertions for the exception contract used across the service."""

    def test_all_exceptions_derive_from_service_exception(self):
        for exc_class in (
            ValidationError,
            HubSpotAuthError,
            ExternalServiceError,
            JobStateError,
        ):
            self.assertTrue(issubclass(exc_class, ServiceException))
            self.assertTrue(issubclass(exc_class, Exception))

    def test_message_and_details_defaults(self):
        exc = ValidationError("token is required")
        self.assertEqual(exc.message, "token is required")
        self.assertEqual(exc.details, {})
        self.assertEqual(str(exc), "token is required")

    def test_details_are_stored_not_shared(self):
        details = {"field": "hubspot_access_token"}
        exc = ValidationError("token is required", details=details)
        self.assertEqual(exc.details, details)
        other = ValidationError("other")
        self.assertEqual(other.details, {})

    def test_external_service_error_carries_status_code(self):
        with_status = ExternalServiceError("HubSpot unavailable", status_code=429)
        self.assertEqual(with_status.status_code, 429)
        self.assertEqual(with_status.details, {})
        self.assertEqual(with_status.message, "HubSpot unavailable")

        without_status = ExternalServiceError("connection timed out")
        self.assertIsNone(without_status.status_code)

    def test_job_state_error_message_only(self):
        exc = JobStateError("Invalid status transition for job abc")
        self.assertEqual(exc.message, "Invalid status transition for job abc")
        self.assertEqual(exc.details, {})

    def test_hubspot_auth_error_attributes(self):
        exc = HubSpotAuthError("invalid or unauthorized HubSpot token")
        self.assertEqual(exc.message, "invalid or unauthorized HubSpot token")
        self.assertEqual(exc.details, {})
