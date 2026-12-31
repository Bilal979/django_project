from django.contrib import admin

from apps.jobs.models import Deal, Job


@admin.register(Job)
class JobAdmin(admin.ModelAdmin):
    list_display = ['id', 'status', 'start_time', 'end_time', 'record_count']
    list_filter = ['status']
    search_fields = ['id']
    readonly_fields = ['id', 'start_time']


@admin.register(Deal)
class DealAdmin(admin.ModelAdmin):
    list_display = ['hubspot_deal_id', 'dealname', 'dealstage', 'amount', '_extracted_at']
    list_filter = ['dealstage']
    search_fields = ['hubspot_deal_id', 'dealname']
    readonly_fields = ['id', '_extracted_at']
