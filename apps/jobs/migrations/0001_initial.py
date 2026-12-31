import uuid

import django.db.models.deletion
from django.db import migrations, models


class Migration(migrations.Migration):

    initial = True

    dependencies = []

    operations = [
        migrations.CreateModel(
            name='Job',
            fields=[
                ('id', models.UUIDField(default=uuid.uuid4, editable=False, primary_key=True, serialize=False)),
                ('hubspot_access_token', models.CharField(max_length=500)),
                ('status', models.CharField(choices=[('pending', 'Pending'), ('in_progress', 'In progress'), ('completed', 'Completed'), ('failed', 'Failed'), ('cancelled', 'Cancelled')], default='pending', max_length=20)),
                ('start_time', models.DateTimeField(auto_now_add=True)),
                ('end_time', models.DateTimeField(blank=True, null=True)),
                ('record_count', models.IntegerField(default=0)),
                ('error_message', models.TextField(blank=True, null=True)),
                ('checkpoint_cursor', models.CharField(blank=True, max_length=500, null=True)),
                ('_tenant_id', models.CharField(default='default', max_length=100)),
            ],
            options={
                'db_table': 'hubspot_jobs',
            },
        ),
        migrations.CreateModel(
            name='Deal',
            fields=[
                ('id', models.UUIDField(default=uuid.uuid4, editable=False, primary_key=True, serialize=False)),
                ('hubspot_deal_id', models.CharField(max_length=100)),
                ('dealname', models.CharField(blank=True, max_length=500, null=True)),
                ('amount', models.DecimalField(blank=True, decimal_places=2, max_digits=20, null=True)),
                ('dealstage', models.CharField(blank=True, max_length=200, null=True)),
                ('closedate', models.DateField(blank=True, null=True)),
                ('createdate', models.DateTimeField(blank=True, null=True)),
                ('hubspot_owner_id', models.CharField(blank=True, max_length=100, null=True)),
                ('pipeline', models.CharField(blank=True, max_length=200, null=True)),
                ('raw_properties', models.JSONField()),
                ('_extracted_at', models.DateTimeField(auto_now_add=True)),
                ('_scan_id', models.CharField(max_length=100)),
                ('_tenant_id', models.CharField(default='default', max_length=100)),
                ('job', models.ForeignKey(on_delete=django.db.models.deletion.CASCADE, related_name='deals', to='jobs.job')),
            ],
            options={
                'db_table': 'hubspot_deals',
            },
        ),
        migrations.AddIndex(
            model_name='job',
            index=models.Index(fields=['status'], name='hubspot_job_status_idx'),
        ),
        migrations.AddIndex(
            model_name='job',
            index=models.Index(fields=['start_time'], name='hubspot_job_start_time_idx'),
        ),
        migrations.AddIndex(
            model_name='deal',
            index=models.Index(fields=['job'], name='hubspot_deal_job_idx'),
        ),
        migrations.AddIndex(
            model_name='deal',
            index=models.Index(fields=['hubspot_deal_id'], name='hubspot_deal_hubspot_deal_id_idx'),
        ),
        migrations.AddIndex(
            model_name='deal',
            index=models.Index(fields=['_scan_id'], name='hubspot_deal__scan_id_idx'),
        ),
    ]
