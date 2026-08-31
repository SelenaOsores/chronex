"""Read-only Django Admin configuration for audit events."""

from django.contrib import admin

from .models import AuditEvent


@admin.register(AuditEvent)
class AuditEventAdmin(admin.ModelAdmin):
    list_display = (
        "created_at",
        "action",
        "actor_identifier",
        "experiment",
        "participation",
        "ip_address",
    )
    list_filter = ("action", "created_at")
    search_fields = ("actor_identifier",)
    date_hierarchy = "created_at"
    ordering = ("-created_at", "-pk")
    readonly_fields = (
        "id",
        "action",
        "actor",
        "actor_identifier",
        "experiment",
        "participation",
        "ip_address",
        "metadata",
        "created_at",
    )
    actions = None

    def has_view_permission(self, request, obj=None):
        return request.user.has_perm(
            "audit.view_auditevent"
        ) or request.user.has_perm(
            "audit.change_auditevent"
        )

    def has_add_permission(self, request):
        return False

    def has_change_permission(self, request, obj=None):
        return False

    def has_delete_permission(self, request, obj=None):
        return False
