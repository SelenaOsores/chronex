"""Django Admin configuration for reaction-test data."""

from django.contrib import admin

from .models import ReactionAttempt


@admin.register(ReactionAttempt)
class ReactionAttemptAdmin(admin.ModelAdmin):
    list_display = (
        "id",
        "participation",
        "phase",
        "stimulus_number",
        "expected_response",
        "participant_response",
        "reaction_time_ms",
        "correct",
        "started_at",
    )
    list_filter = (
        "phase",
        "is_valid",
        "correct",
        "participation__experiment",
    )
    search_fields = (
        "=participation__id",
        "participation__experiment__name",
        "expected_response",
        "participant_response",
    )
    list_select_related = ("participation", "participation__experiment")
    ordering = ("participation", "stimulus_number")
    readonly_fields = (
        "participation",
        "phase",
        "is_valid",
        "stimulus_number",
        "expected_response",
        "participant_response",
        "reaction_time_ms",
        "correct",
        "started_at",
        "responded_at",
    )
    actions = None

    def has_add_permission(self, request):
        return False

    def has_delete_permission(self, request, obj=None):
        return False

    def has_change_permission(self, request, obj=None):
        return False
