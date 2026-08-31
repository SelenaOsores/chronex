from django.contrib import admin

from .models import Participation, VariableResponse


class VariableResponseInline(admin.TabularInline):
    model = VariableResponse
    extra = 0
    can_delete = False
    fields = (
        "variable",
        "numeric_value",
        "boolean_value",
        "variable_option",
        "display_selected_options",
    )
    readonly_fields = fields

    def has_add_permission(self, request, obj=None):
        return False

    def has_change_permission(self, request, obj=None):
        return False

    @admin.display(description="Opciones seleccionadas")
    def display_selected_options(self, obj):
        return "; ".join(
            obj.selected_options.order_by("order", "pk").values_list(
                "value", flat=True
            )
        )


@admin.register(Participation)
class ParticipationAdmin(admin.ModelAdmin):
    list_display = (
        "id",
        "experiment",
        "status",
        "included",
        "start_time",
    )
    list_filter = ("status", "included", "experiment")
    search_fields = ("experiment__name", "browser_token")
    date_hierarchy = "start_time"
    list_select_related = ("experiment",)
    ordering = ("-start_time",)
    readonly_fields = (
        "experiment",
        "start_time",
        "end_time",
        "status",
        "included",
        "exclusion_reason",
        "browser_token",
    )
    inlines = (VariableResponseInline,)
    actions = None

    def has_add_permission(self, request):
        return False

    def has_delete_permission(self, request, obj=None):
        return False

    def has_change_permission(self, request, obj=None):
        return False


@admin.register(VariableResponse)
class VariableResponseAdmin(admin.ModelAdmin):
    list_display = ("participation", "variable", "display_value")
    list_filter = ("variable__type", "variable__experiment")
    search_fields = ("variable__name", "variable__experiment__name")
    list_select_related = ("participation", "variable", "variable_option")
    readonly_fields = (
        "participation",
        "variable",
        "numeric_value",
        "boolean_value",
        "variable_option",
        "display_selected_options",
    )
    actions = None

    @admin.display(description="Valor")
    def display_value(self, obj):
        if obj.numeric_value is not None:
            return obj.numeric_value
        if obj.boolean_value is not None:
            return "Sí" if obj.boolean_value else "No"
        if obj.variable_option_id is not None:
            return obj.variable_option
        return self.display_selected_options(obj)

    @admin.display(description="Opciones seleccionadas")
    def display_selected_options(self, obj):
        return "; ".join(
            obj.selected_options.order_by("order", "pk").values_list(
                "value", flat=True
            )
        )

    def has_add_permission(self, request):
        return False

    def has_delete_permission(self, request, obj=None):
        return False

    def has_change_permission(self, request, obj=None):
        return False
