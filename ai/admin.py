from django.contrib import admin

from .models import Conversation, GenerationRun


@admin.register(GenerationRun)
class GenerationRunAdmin(admin.ModelAdmin):
    list_display = ["id", "household", "kind", "state", "week_start", "cost", "created_at"]
    list_filter = ["kind", "state"]
    raw_id_fields = ["household", "actor", "draft", "conversation"]
    readonly_fields = ["job_id", "created_at", "started_at", "finished_at"]


@admin.register(Conversation)
class ConversationAdmin(admin.ModelAdmin):
    list_display = ["id", "household", "updated_at"]
    raw_id_fields = ["household"]
