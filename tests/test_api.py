"""
Seeded endpoint tests for the HubSpot Deals ETL API.

Uses Django TestCase with SQLite (DB_ENGINE=sqlite in test environment).
HubSpot HTTP calls and thread spawning are mocked — no network calls.
"""
from unittest.mock import patch, MagicMock
from django.test import TestCase
from django.urls import reverse
from rest_framework.test import APIClient
from rest_framework import status

from apps.jobs.models import Job, Deal
from tests.fixtures.seed_data import (
    seed_all, make_pending_job, make_completed_job,
    make_deals_for_job, make_zero_deals_job,
    seed_deterministic_timestamps, JOB_IDS, MOCK_HUBSPOT_DEALS,
)


class HealthCheckTests(TestCase):
    """Tests for GET /api/v1/health/"""

    def setUp(self):
        self.client = APIClient()

    def test_health_returns_200_with_ok_status(self):
        response = self.client.get('/api/v1/health/')
        self.assertEqual(response.status_code, status.HTTP_200_OK)
        self.assertEqual(response.data['status'], 'ok')
        self.assertEqual(response.data['database'], 'ok')

    def test_health_returns_503_on_db_failure(self):
        with patch('apps.api.views.health.connection') as mock_conn:
            mock_conn.cursor.side_effect = Exception("DB unavailable")
            response = self.client.get('/api/v1/health/')
        self.assertEqual(response.status_code, status.HTTP_503_SERVICE_UNAVAILABLE)
        self.assertEqual(response.data['status'], 'unhealthy')
        self.assertEqual(response.data['database'], 'error')
        self.assertIn('detail', response.data)


class ScanStartTests(TestCase):
    """Tests for POST /api/v1/scan/start/"""

    def setUp(self):
        self.client = APIClient()

    @patch('apps.api.views.scan.ExtractionService')
    def test_start_creates_job_and_returns_202(self, MockService):
        MockService.return_value.start_async.return_value = None
        response = self.client.post(
            '/api/v1/scan/start/',
            {'hubspot_access_token': 'valid-token'},
            format='json',
        )
        self.assertEqual(response.status_code, status.HTTP_202_ACCEPTED)
        self.assertIn('job_id', response.data)
        self.assertEqual(response.data['status'], 'pending')
        MockService.return_value.start_async.assert_called_once()

    @patch('apps.api.views.scan.ExtractionService')
    def test_start_saves_job_to_db(self, MockService):
        MockService.return_value.start_async.return_value = None
        response = self.client.post(
            '/api/v1/scan/start/',
            {'hubspot_access_token': 'token-abc'},
            format='json',
        )
        job_id = response.data['job_id']
        job = Job.objects.get(id=job_id)
        self.assertEqual(job.status, Job.STATUS_PENDING)
        self.assertEqual(job.hubspot_access_token, 'token-abc')

    def test_start_returns_400_for_missing_token(self):
        response = self.client.post('/api/v1/scan/start/', {}, format='json')
        self.assertEqual(response.status_code, status.HTTP_400_BAD_REQUEST)
        self.assertIn('hubspot_access_token', response.data)

    def test_start_returns_400_for_blank_token(self):
        response = self.client.post(
            '/api/v1/scan/start/',
            {'hubspot_access_token': '   '},
            format='json',
        )
        self.assertEqual(response.status_code, status.HTTP_400_BAD_REQUEST)


class ScanStatusTests(TestCase):
    """Tests for GET /api/v1/scan/status/<job_id>/"""

    def setUp(self):
        self.client = APIClient()
        self.jobs = seed_all()
        seed_deterministic_timestamps()

    def test_status_pending_job(self):
        job_id = JOB_IDS['pending']
        response = self.client.get(f'/api/v1/scan/status/{job_id}/')
        self.assertEqual(response.status_code, status.HTTP_200_OK)
        self.assertEqual(response.data['status'], 'pending')

    def test_status_in_progress_job(self):
        job_id = JOB_IDS['in_progress']
        response = self.client.get(f'/api/v1/scan/status/{job_id}/')
        self.assertEqual(response.status_code, status.HTTP_200_OK)
        self.assertEqual(response.data['status'], 'in_progress')
        self.assertEqual(response.data['record_count'], 50)

    def test_status_completed_job(self):
        job_id = JOB_IDS['completed']
        response = self.client.get(f'/api/v1/scan/status/{job_id}/')
        self.assertEqual(response.status_code, status.HTTP_200_OK)
        self.assertEqual(response.data['status'], 'completed')
        self.assertEqual(response.data['record_count'], 5)
        self.assertIsNotNone(response.data['end_time'])

    def test_status_failed_job(self):
        job_id = JOB_IDS['failed']
        response = self.client.get(f'/api/v1/scan/status/{job_id}/')
        self.assertEqual(response.status_code, status.HTTP_200_OK)
        self.assertEqual(response.data['status'], 'failed')
        self.assertIsNotNone(response.data['error_message'])

    def test_status_cancelled_job(self):
        job_id = JOB_IDS['cancelled']
        response = self.client.get(f'/api/v1/scan/status/{job_id}/')
        self.assertEqual(response.status_code, status.HTTP_200_OK)
        self.assertEqual(response.data['status'], 'cancelled')

    def test_status_unknown_job_returns_404(self):
        fake_id = '00000000-0000-0000-0000-999999999999'
        response = self.client.get(f'/api/v1/scan/status/{fake_id}/')
        self.assertEqual(response.status_code, status.HTTP_404_NOT_FOUND)


class ScanResultTests(TestCase):
    """Tests for GET /api/v1/scan/result/<job_id>/"""

    def setUp(self):
        self.client = APIClient()
        self.jobs = seed_all()
        seed_deterministic_timestamps()

    def test_result_returns_paginated_deals_for_completed_job(self):
        job_id = JOB_IDS['completed']
        response = self.client.get(f'/api/v1/scan/result/{job_id}/')
        self.assertEqual(response.status_code, status.HTTP_200_OK)
        self.assertEqual(response.data['count'], 5)
        self.assertEqual(len(response.data['results']), 5)

    def test_result_deals_contain_expected_fields(self):
        job_id = JOB_IDS['completed']
        response = self.client.get(f'/api/v1/scan/result/{job_id}/')
        deal = response.data['results'][0]
        for field in ['hubspot_deal_id', 'dealname', 'amount', 'dealstage',
                      'closedate', 'createdate', 'hubspot_owner_id', 'pipeline', 'raw_properties']:
            self.assertIn(field, deal)

    def test_result_deals_match_mock_payloads(self):
        job_id = JOB_IDS['completed']
        response = self.client.get(f'/api/v1/scan/result/{job_id}/')
        returned_ids = {d['hubspot_deal_id'] for d in response.data['results']}
        expected_ids = {p['id'] for p in MOCK_HUBSPOT_DEALS}
        self.assertEqual(returned_ids, expected_ids)

    def test_result_zero_deals_job(self):
        job_id = JOB_IDS['zero_deals']
        response = self.client.get(f'/api/v1/scan/result/{job_id}/')
        self.assertEqual(response.status_code, status.HTTP_200_OK)
        self.assertEqual(response.data['count'], 0)
        self.assertEqual(response.data['results'], [])

    def test_result_pending_job_returns_409(self):
        job_id = JOB_IDS['pending']
        response = self.client.get(f'/api/v1/scan/result/{job_id}/')
        self.assertEqual(response.status_code, status.HTTP_409_CONFLICT)

    def test_result_in_progress_job_returns_409(self):
        job_id = JOB_IDS['in_progress']
        response = self.client.get(f'/api/v1/scan/result/{job_id}/')
        self.assertEqual(response.status_code, status.HTTP_409_CONFLICT)

    def test_result_unknown_job_returns_404(self):
        fake_id = '00000000-0000-0000-0000-999999999999'
        response = self.client.get(f'/api/v1/scan/result/{fake_id}/')
        self.assertEqual(response.status_code, status.HTTP_404_NOT_FOUND)

    def test_result_pagination_limit(self):
        job_id = JOB_IDS['completed']
        response = self.client.get(f'/api/v1/scan/result/{job_id}/?limit=2')
        self.assertEqual(response.status_code, status.HTTP_200_OK)
        self.assertEqual(response.data['count'], 5)
        self.assertEqual(len(response.data['results']), 2)
        self.assertIsNotNone(response.data['next'])

    def test_result_pagination_offset(self):
        job_id = JOB_IDS['completed']
        response = self.client.get(f'/api/v1/scan/result/{job_id}/?limit=2&offset=4')
        self.assertEqual(response.status_code, status.HTTP_200_OK)
        self.assertEqual(len(response.data['results']), 1)
        self.assertIsNone(response.data['next'])


class CancelScanTests(TestCase):
    """Tests for POST /api/v1/scan/cancel/<job_id>/"""

    def setUp(self):
        self.client = APIClient()

    def test_cancel_pending_job_returns_200(self):
        job = make_pending_job()
        response = self.client.post(f'/api/v1/scan/cancel/{job.id}/')
        self.assertEqual(response.status_code, status.HTTP_200_OK)
        self.assertEqual(response.data['status'], 'cancelled')

    def test_cancel_pending_job_updates_db(self):
        job = make_pending_job()
        self.client.post(f'/api/v1/scan/cancel/{job.id}/')
        job.refresh_from_db()
        self.assertEqual(job.status, Job.STATUS_CANCELLED)
        self.assertIsNotNone(job.end_time)

    def test_cancel_completed_job_returns_409(self):
        job = make_completed_job()
        response = self.client.post(f'/api/v1/scan/cancel/{job.id}/')
        self.assertEqual(response.status_code, status.HTTP_409_CONFLICT)

    def test_cancel_unknown_job_returns_404(self):
        fake_id = '00000000-0000-0000-0000-999999999999'
        response = self.client.post(f'/api/v1/scan/cancel/{fake_id}/')
        self.assertEqual(response.status_code, status.HTTP_404_NOT_FOUND)


class RemoveScanTests(TestCase):
    """Tests for DELETE /api/v1/scan/remove/<job_id>/"""

    def setUp(self):
        self.client = APIClient()

    def test_remove_job_returns_204(self):
        job = make_completed_job()
        make_deals_for_job(job)
        response = self.client.delete(f'/api/v1/scan/remove/{job.id}/')
        self.assertEqual(response.status_code, status.HTTP_204_NO_CONTENT)

    def test_remove_deletes_job_and_deals(self):
        job = make_completed_job()
        make_deals_for_job(job)
        job_id = job.id
        self.client.delete(f'/api/v1/scan/remove/{job_id}/')
        self.assertFalse(Job.objects.filter(id=job_id).exists())
        self.assertFalse(Deal.objects.filter(_scan_id=str(job_id)).exists())

    def test_remove_unknown_job_returns_404(self):
        fake_id = '00000000-0000-0000-0000-999999999999'
        response = self.client.delete(f'/api/v1/scan/remove/{fake_id}/')
        self.assertEqual(response.status_code, status.HTTP_404_NOT_FOUND)

    def test_removed_job_status_returns_404(self):
        job = make_pending_job()
        job_id = job.id
        self.client.delete(f'/api/v1/scan/remove/{job_id}/')
        response = self.client.get(f'/api/v1/scan/status/{job_id}/')
        self.assertEqual(response.status_code, status.HTTP_404_NOT_FOUND)


class JobsListTests(TestCase):
    """Tests for GET /api/v1/jobs/jobs/"""

    def setUp(self):
        self.client = APIClient()
        self.jobs = seed_all()
        seed_deterministic_timestamps()

    def test_jobs_list_returns_all_jobs(self):
        response = self.client.get('/api/v1/jobs/jobs/')
        self.assertEqual(response.status_code, status.HTTP_200_OK)
        self.assertEqual(response.data['count'], 6)

    def test_jobs_list_ordered_by_start_time_desc(self):
        response = self.client.get('/api/v1/jobs/jobs/')
        results = response.data['results']
        times = [r['start_time'] for r in results]
        self.assertEqual(times, sorted(times, reverse=True))

    def test_jobs_list_status_filter_completed(self):
        response = self.client.get('/api/v1/jobs/jobs/?status=completed')
        self.assertEqual(response.status_code, status.HTTP_200_OK)
        for job in response.data['results']:
            self.assertEqual(job['status'], 'completed')

    def test_jobs_list_status_filter_failed(self):
        response = self.client.get('/api/v1/jobs/jobs/?status=failed')
        self.assertEqual(response.data['count'], 1)

    def test_jobs_list_invalid_status_returns_400(self):
        response = self.client.get('/api/v1/jobs/jobs/?status=invalid_status')
        self.assertEqual(response.status_code, status.HTTP_400_BAD_REQUEST)


class JobsStatisticsTests(TestCase):
    """Tests for GET /api/v1/jobs/statistics/"""

    def setUp(self):
        self.client = APIClient()
        self.jobs = seed_all()
        seed_deterministic_timestamps()

    def test_statistics_returns_200(self):
        response = self.client.get('/api/v1/jobs/statistics/')
        self.assertEqual(response.status_code, status.HTTP_200_OK)

    def test_statistics_total_jobs(self):
        response = self.client.get('/api/v1/jobs/statistics/')
        self.assertEqual(response.data['total_jobs'], 6)

    def test_statistics_completed_jobs(self):
        response = self.client.get('/api/v1/jobs/statistics/')
        self.assertEqual(response.data['completed_jobs'], 2)  # completed + zero_deals

    def test_statistics_failed_jobs(self):
        response = self.client.get('/api/v1/jobs/statistics/')
        self.assertEqual(response.data['failed_jobs'], 1)

    def test_statistics_has_average_duration(self):
        response = self.client.get('/api/v1/jobs/statistics/')
        self.assertIn('average_duration_seconds', response.data)
        self.assertGreaterEqual(response.data['average_duration_seconds'], 0)
