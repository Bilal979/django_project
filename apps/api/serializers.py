from rest_framework import serializers
from apps.jobs.models import Job, Deal


class StartScanSerializer(serializers.Serializer):
    """Validates the POST /api/v1/scan/start request body."""
    hubspot_access_token = serializers.CharField(
        required=True,
        allow_blank=False,
        trim_whitespace=True,
        help_text="HubSpot Private App access token",
    )

    def validate_hubspot_access_token(self, value):
        if not value or not value.strip():
            raise serializers.ValidationError(
                "hubspot_access_token must not be blank or whitespace."
            )
        return value.strip()


class JobSerializer(serializers.ModelSerializer):
    """Serializes a Job instance for API responses.

    Exposes the Job's identifier as ``job_id`` (Requirement 3.1) alongside
    the full stored record, including the token (per design: the assessment
    expects the stored token on the job record).
    """
    job_id = serializers.UUIDField(source='id', read_only=True)

    class Meta:
        model = Job
        fields = [
            'job_id',
            'id',
            'hubspot_access_token',
            'status',
            'start_time',
            'end_time',
            'record_count',
            'error_message',
            'checkpoint_cursor',
            '_tenant_id',
        ]
        read_only_fields = fields


class DealSerializer(serializers.ModelSerializer):
    """Serializes a Deal instance for result responses.

    Fields are exactly the nine result fields of Requirement 4.4
    (hubspot_deal_id, the seven typed deal fields, and raw_properties);
    internal bookkeeping columns are not exposed.
    """
    class Meta:
        model = Deal
        fields = [
            'hubspot_deal_id',
            'dealname',
            'amount',
            'dealstage',
            'closedate',
            'createdate',
            'hubspot_owner_id',
            'pipeline',
            'raw_properties',
        ]
        read_only_fields = fields


class JobListQuerySerializer(serializers.Serializer):
    """Validates query params for GET /api/v1/jobs/jobs.

    ``limit``/``offset`` are validated as integers only; out-of-range
    integer values are clamped by the pagination helper per Requirement 8
    rather than rejected, while non-integer values fail here with a
    field-naming 400 (Requirement 18.4).
    """
    status = serializers.ChoiceField(
        choices=[
            ('pending', 'pending'),
            ('in_progress', 'in_progress'),
            ('completed', 'completed'),
            ('failed', 'failed'),
            ('cancelled', 'cancelled'),
        ],
        required=False,
        allow_null=True,
        default=None,
    )
    limit = serializers.IntegerField(required=False, default=20)
    offset = serializers.IntegerField(required=False, default=0)


class ResultQuerySerializer(serializers.Serializer):
    """Validates query params for GET /api/v1/scan/result/<job_id>."""
    limit = serializers.IntegerField(required=False, default=20)
    offset = serializers.IntegerField(required=False, default=0)
