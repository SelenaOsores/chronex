from django.contrib import admin
from django.db.models import Count

from .models import Experiment, Variable, VariableOption


class VariableInline(admin.TabularInline):
    model = Variable
    extra = 0
    fields = ("name", "type", "order")
    ordering = ("order",)
    readonly_fields = fields
    can_delete = False

    def has_add_permission(self, request, obj=None):
        return False

    def has_change_permission(self, request, obj=None):
        return False


class VariableOptionInline(admin.TabularInline):
    model = VariableOption
    extra = 0
    fields = ("value", "order")
    ordering = ("order",)
    readonly_fields = fields
    can_delete = False

    def has_add_permission(self, request, obj=None):
        return False

    def has_change_permission(self, request, obj=None):
        return False

    def has_delete_permission(self, request, obj=None):
        return False


@admin.register(Experiment)
class ExperimentAdmin(admin.ModelAdmin):
    list_display = (
        "name",
        "researcher",
        "status",
        "participation_count",
        "created_at",
        "updated_at",
        "closing_date",
    )
    list_filter = (
        "status",
        "created_at",
        "updated_at",
        "closing_date",
    )
    search_fields = (
        "name",
        "description",
        "researcher__email",
        "researcher__first_name",
        "researcher__last_name",
    )
    readonly_fields = (
        "id",
        "researcher",
        "name",
        "description",
        "status",
        "participation_count",
        "public_token",
        "created_at",
        "updated_at",
        "activation_date",
        "completion_date",
        "consolidation_date",
        "closing_date",
        "participant_limit",
        "practice_attempts",
        "official_attempts",
        "min_wait_time_ms",
        "max_wait_time_ms",
        "minimum_valid_reaction_time_ms",
        "maximum_valid_reaction_time_ms",
        "show_average",
        "show_median",
        "show_minimum",
        "show_maximum",
        "show_valid_attempts",
        "show_invalid_attempts",
    )
    ordering = ("-created_at",)
    date_hierarchy = "created_at"
    actions = None
    inlines = (VariableInline,)

    def get_queryset(self, request):
        return (
            super()
            .get_queryset(request)
            .select_related("researcher")
            .annotate(participant_count=Count("participations"))
        )

    @admin.display(
        description="Participaciones",
        ordering="participant_count",
    )
    def participation_count(self, obj):
        return obj.participant_count

    def has_add_permission(self, request):
        return False

    def has_change_permission(self, request, obj=None):
        return False

    def has_delete_permission(self, request, obj=None):
        return False


@admin.register(Variable)
class VariableAdmin(admin.ModelAdmin):
    list_display = ("name", "experiment", "type", "order")
    list_filter = ("type",)
    search_fields = ("name", "experiment__name")
    ordering = ("experiment", "order")
    inlines = (VariableOptionInline,)
    readonly_fields = ("id", "experiment", "name", "description", "type", "order")
    actions = None

    def has_add_permission(self, request):
        return False

    def has_change_permission(self, request, obj=None):
        return False

    def has_delete_permission(self, request, obj=None):
        return False


@admin.register(VariableOption)
class VariableOptionAdmin(admin.ModelAdmin):
    list_display = ("value", "variable", "order")
    search_fields = ("value", "variable__name", "variable__experiment__name")
    ordering = ("variable", "order")
    readonly_fields = ("id", "variable", "value", "order")
    actions = None

    def has_add_permission(self, request):
        return False

    def has_change_permission(self, request, obj=None):
        return False

    def has_delete_permission(self, request, obj=None):
        return False
