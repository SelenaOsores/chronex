"""Read-only Django Admin configuration for analysis results."""

from django.contrib import admin

from .models import AnalysisResult


@admin.register(AnalysisResult)
class AnalysisResultAdmin(admin.ModelAdmin):
    list_display = (
        "id",
        "participation",
        "total_attempts",
        "valid_attempts",
        "correct_attempts",
        "incorrect_attempts",
        "mean_reaction_time_ms",
        "calculated_at",
    )
    list_filter = ("calculated_at", "participation__experiment")
    search_fields = (
        "=participation__id",
        "participation__experiment__name",
    )
    list_select_related = ("participation", "participation__experiment")
    ordering = ("-calculated_at", "id")
    readonly_fields = (
        "participation",
        "total_attempts",
        "valid_attempts",
        "correct_attempts",
        "incorrect_attempts",
        "mean_reaction_time_ms",
        "median_reaction_time_ms",
        "standard_deviation_ms",
        "minimum_reaction_time_ms",
        "maximum_reaction_time_ms",
        "calculated_at",
    )
    actions = None

    def has_add_permission(self, request):
        return False

    def has_delete_permission(self, request, obj=None):
        return False

    def has_change_permission(self, request, obj=None):
        return False
