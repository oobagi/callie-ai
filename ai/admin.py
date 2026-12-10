from django.contrib import admin

from .models import GenerationRun


@admin.register(GenerationRun)
class GenerationRunAdmin(admin.ModelAdmin):
    list_display = ["id", "household", "kind", "state", "week_start", "cost", "created_at"]
    list_filter = ["kind", "state"]
    raw_id_fields = ["household", "actor", "draft"]
    readonly_fields = ["job_id", "created_at", "started_at", "finished_at"]
