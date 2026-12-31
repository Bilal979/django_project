"""
Edge-case and extraction failure tests for the HubSpot Deals ETL API.
All HubSpot HTTP calls are mocked — no network calls.
"""
from unittest.mock import patch
from django.test import TestCase
from rest_framework.test import APIClient
from rest_framework import status

from apps.jobs.models import Job, Deal
from apps.extraction.extraction_service import ExtractionService
from apps.extraction.hubspot_client import DealsPage
from utils.exceptions import HubSpotAuthError, ExternalServiceError
from tests.fixtures.seed_data import (
    make_pending_job, make_completed_job, make_failed_job,
    make_cancelled_job, make_in_progress_job, MOCK_HUBSPOT_DEALS,
)


class TokenValidationTests(TestCase):
    def setUp(self):
        self.client = APIClient()

    def test_missing_token_returns_400(self):
        response = self.client.post('/api/v1/scan/start/', {}, format='json')
        self.assertEqual(response.status_code, status.HTTP_400_BAD_REQUEST)
        self.assertIn('hubspot_access_token', response.data)

    def test_blank_token_returns_400(self):
        response = self.client.post(
            '/api/v1/scan/start/',
            {'hubspot_access_token': ''},
            format='json',
        )
        self.assertEqual(response.status_code, status.HTTP_400_BAD_REQUEST)
        self.assertIn('hubspot_access_token', response.data)

    def test_whitespace_token_returns_400(self):
        response = self.client.post(
            '/api/v1/scan/start/',
            {'hubspot_access_token': '   '},
            format='json',
        )
        self.assertEqual(response.status_code, status.HTTP_400_BAD_REQUEST)
        self.assertIn('hubspot_access_token', response.data)

    def test_malformed_body_returns_400(self):
        response = self.client.post(
            '/api/v1/scan/start/',
            'not-json',
            content_type='application/json',
        )
        self.assertEqual(response.status_code, status.HTTP_400_BAD_REQUEST)


class NotFoundTests(TestCase):
    def setUp(self):
        self.client = APIClient()
        self.fake_id = '00000000-0000-0000-0000-999999999999'

    def test_status_unknown_id_returns_404(self):
        response = self.client.get(f'/api/v1/scan/status/{self.fake_id}/')
        self.assertEqual(response.status_code, status.HTTP_404_NOT_FOUND)

    def test_result_unknown_id_returns_404(self):
        response = self.client.get(f'/api/v1/scan/result/{self.fake_id}/')
        self.assertEqual(response.status_code, status.HTTP_404_NOT_FOUND)

    def test_cancel_unknown_id_returns_404(self):
        response = self.client.post(f'/api/v1/scan/cancel/{self.fake_id}/')
        self.assertEqual(response.status_code, status.HTTP_404_NOT_FOUND)

    def test_remove_unknown_id_returns_404(self):
        response = self.client.delete(f'/api/v1/scan/remove/{self.fake_id}/')
        self.assertEqual(response.status_code, status.HTTP_404_NOT_FOUND)

    def test_malformed_id_status_returns_404(self):
        response = self.client.get('/api/v1/scan/status/not-a-uuid/')
        self.assertEqual(response.status_code, status.HTTP_404_NOT_FOUND)

    def test_malformed_id_cancel_returns_404(self):
        response = self.client.get('/api/v1/scan/cancel/INJECTION_ATTEMPT/')
        self.assertEqual(response.status_code, status.HTTP_404_NOT_FOUND)


class ConflictTests(TestCase):
    def setUp(self):
        self.client = APIClient()

    def test_result_for_pending_job_returns_409(self):
        job = make_pending_job()
        response = self.client.get(f'/api/v1/scan/result/{job.id}/')
        self.assertEqual(response.status_code, status.HTTP_409_CONFLICT)
        self.assertIn('job_status', response.data)

    def test_result_for_in_progress_job_returns_409(self):
        job = make_in_progress_job()
        response = self.client.get(f'/api/v1/scan/result/{job.id}/')
        self.assertEqual(response.status_code, status.HTTP_409_CONFLICT)

    def test_result_for_failed_job_returns_409(self):
        job = make_failed_job()
        response = self.client.get(f'/api/v1/scan/result/{job.id}/')
        self.assertEqual(response.status_code, status.HTTP_409_CONFLICT)

    def test_cancel_completed_job_returns_409(self):
        job = make_completed_job()
        response = self.client.post(f'/api/v1/scan/cancel/{job.id}/')
        self.assertEqual(response.status_code, status.HTTP_409_CONFLICT)

    def test_cancel_failed_job_returns_409(self):
        job = make_failed_job()
        response = self.client.post(f'/api/v1/scan/cancel/{job.id}/')
        self.assertEqual(response.status_code, status.HTTP_409_CONFLICT)

    def test_cancel_cancelled_job_returns_409(self):
        job = make_cancelled_job()
        response = self.client.post(f'/api/v1/scan/cancel/{job.id}/')
        self.assertEqual(response.status_code, status.HTTP_409_CONFLICT)


class PaginationValidationTests(TestCase):
    def setUp(self):
        self.client = APIClient()
        self.job = make_completed_job()

    def test_non_integer_limit_returns_400(self):
        response = self.client.get(
            f'/api/v1/scan/result/{self.job.id}/?limit=abc'
        )
        self.assertEqual(response.status_code, status.HTTP_400_BAD_REQUEST)
        self.assertIn('limit', str(response.data))

    def test_non_integer_offset_returns_400(self):
        response = self.client.get(
            f'/api/v1/scan/result/{self.job.id}/?offset=xyz'
        )
        self.assertEqual(response.status_code, status.HTTP_400_BAD_REQUEST)
        self.assertIn('offset', str(response.data))

    def test_jobs_list_non_integer_limit_returns_400(self):
        response = self.client.get('/api/v1/jobs/jobs/?limit=bad')
        self.assertEqual(response.status_code, status.HTTP_400_BAD_REQUEST)


class ExtractionFailureTests(TestCase):
    def setUp(self):
        self.client = APIClient()

    def test_auth_error_sets_job_to_failed(self):
        job = Job.objects.create(
            hubspot_access_token='bad-token',
            status=Job.STATUS_PENDING,
        )
        with patch('apps.extraction.extraction_service.HubSpotClient') as MockClient:
            MockClient.return_value.fetch_deals_page.side_effect = HubSpotAuthError(
                "Authentication failed"
            )
            MockClient.return_value.close.return_value = None
            service = ExtractionService(job_id=job.id)
            service.run_sync()

        job.refresh_from_db()
        self.assertEqual(job.status, Job.STATUS_FAILED)
        self.assertIsNotNone(job.error_message)
        self.assertIn('token', job.error_message.lower())

    def test_connection_error_sets_job_to_failed(self):
        job = Job.objects.create(
            hubspot_access_token='some-token',
            status=Job.STATUS_PENDING,
        )
        with patch('apps.extraction.extraction_service.HubSpotClient') as MockClient:
            MockClient.return_value.fetch_deals_page.side_effect = ExternalServiceError(
                "Connection failed"
            )
            MockClient.return_value.close.return_value = None
            service = ExtractionService(job_id=job.id)
            service.run_sync()

        job.refresh_from_db()
        self.assertEqual(job.status, Job.STATUS_FAILED)
        self.assertIsNotNone(job.error_message)
        self.assertIsNotNone(job.end_time)


class FiveDealExtractionTest(TestCase):
    def setUp(self):
        self.client = APIClient()

    def test_five_deals_extracted_and_stored(self):
        page1 = DealsPage(deals=MOCK_HUBSPOT_DEALS[:3], after='cursor_page_2')
        page2 = DealsPage(deals=MOCK_HUBSPOT_DEALS[3:], after=None)

        job = Job.objects.create(
            hubspot_access_token='valid-token',
            status=Job.STATUS_PENDING,
        )
        with patch('apps.extraction.extraction_service.HubSpotClient') as MockClient:
            MockClient.return_value.fetch_deals_page.side_effect = [page1, page2]
            MockClient.return_value.close.return_value = None
            service = ExtractionService(job_id=job.id)
            service.run_sync()

        job.refresh_from_db()
        self.assertEqual(job.status, Job.STATUS_COMPLETED)
        self.assertEqual(job.record_count, 5)
        self.assertIsNotNone(job.end_time)
        self.assertIsNone(job.checkpoint_cursor)

        stored_ids = set(
            Deal.objects.filter(job=job).values_list('hubspot_deal_id', flat=True)
        )
        expected_ids = {p['id'] for p in MOCK_HUBSPOT_DEALS}
        self.assertEqual(stored_ids, expected_ids)

    def test_extraction_via_api_start(self):
        with patch('apps.api.views.scan.ExtractionService') as MockService:
            MockService.return_value.start_async.return_value = None
            response = self.client.post(
                '/api/v1/scan/start/',
                {'hubspot_access_token': 'valid-token'},
                format='json',
            )

        self.assertEqual(response.status_code, status.HTTP_202_ACCEPTED)
        job_id = response.data['job_id']
        job = Job.objects.get(id=job_id)
        self.assertEqual(job.status, Job.STATUS_PENDING)
