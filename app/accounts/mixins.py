"""Reusable role-based access mixins for Chronex views."""

from django.contrib.auth.mixins import LoginRequiredMixin
from django.core.exceptions import PermissionDenied

from core.choices import UserRole


class ResearcherRequiredMixin(LoginRequiredMixin):
    """Require an authenticated user with the researcher role.

    Anonymous users retain Django's normal login redirect. Authenticated users
    with any other role receive HTTP 403.
    """

    def dispatch(self, request, *args, **kwargs):
        if (
            request.user.is_authenticated
            and request.user.role != UserRole.RESEARCHER
        ):
            raise PermissionDenied(
                "This area is available only to researchers."
            )
        return super().dispatch(request, *args, **kwargs)


class AdminRequiredMixin(LoginRequiredMixin):
    """Require an authenticated, active Chronex administrator."""

    def dispatch(self, request, *args, **kwargs):
        if request.user.is_authenticated and (
            not request.user.is_active
            or request.user.role != UserRole.ADMIN
        ):
            raise PermissionDenied(
                "This area is available only to administrators."
            )
        return super().dispatch(request, *args, **kwargs)
