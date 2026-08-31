from django.contrib import admin
from django.contrib.auth.models import Group
from .models import User


if admin.site.is_registered(Group):
    admin.site.unregister(Group)


@admin.register(User)
class UserAdmin(admin.ModelAdmin):
    """Technical, read-only inspection of Chronex accounts."""

    list_display = (
        "email",
        "full_name",
        "role",
        "is_active",
        "is_superuser",
        "date_joined",
    )
    list_filter = ("role", "is_active", "is_superuser")
    search_fields = ("email", "first_name", "last_name")
    ordering = ("email",)
    readonly_fields = (
        "id",
        "email",
        "first_name",
        "last_name",
        "role",
        "is_active",
        "is_superuser",
        "date_joined",
        "last_login",
    )
    actions = None

    fieldsets = (
        (
            "Identidad",
            {"fields": ("email", "first_name", "last_name")},
        ),
        (
            "Rol y estado",
            {
                "fields": (
                    "role",
                    "is_active",
                    "is_superuser",
                )
            },
        ),
        ("Fechas", {"fields": ("date_joined", "last_login")}),
    )
    @admin.display(description="Nombre completo", ordering="last_name")
    def full_name(self, obj):
        return obj.get_full_name()

    def has_add_permission(self, request):
        return False

    def has_change_permission(self, request, obj=None):
        return False

    def has_delete_permission(self, request, obj=None):
        return False
