"""
Admin module for the MOE training record deliveries.
"""
from django.contrib import admin

from eox_nelp.moe.models import MOETrainingRecordDelivery


@admin.register(MOETrainingRecordDelivery)
class MOETrainingRecordDeliveryAdmin(admin.ModelAdmin):
    """Read-mostly view of the delivery ledger, to answer "did this record reach MOE?"."""
    raw_id_fields = ["user"]
    list_display = ("national_id", "course_id", "acknowledged", "attempts", "last_status_code", "updated_at")
    list_filter = ("acknowledged", "last_status_code")
    search_fields = ("national_id", "course_id", "user__username")
    readonly_fields = ("created_at", "updated_at", "acknowledged_at", "last_response")
    ordering = ("-updated_at",)
