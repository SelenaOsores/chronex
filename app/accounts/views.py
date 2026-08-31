"""Authentication and password recovery views for Chronex accounts."""

from django.contrib.auth.views import (
    LoginView,
    LogoutView,
    PasswordResetCompleteView,
    PasswordResetConfirmView,
    PasswordResetDoneView,
    PasswordResetView,
)
from django.urls import reverse, reverse_lazy

from core.choices import UserRole

from .forms import AccountAuthenticationForm


class BootstrapFormMixin:
    """Apply Bootstrap controls to forms supplied by Django auth views."""

    def get_form(self, form_class=None):
        form = super().get_form(form_class)
        for field in form.fields.values():
            field.widget.attrs.setdefault("class", "form-control")
        return form


class AccountLoginView(LoginView):
    template_name = "accounts/login.html"
    authentication_form = AccountAuthenticationForm
    redirect_authenticated_user = True

    def get_success_url(self):
        """Send each account role to its corresponding interface."""

        if self.request.user.role == UserRole.ADMIN:
            return reverse("administration:dashboard")

        if self.request.user.role == UserRole.RESEARCHER:
            return self.get_redirect_url() or reverse("experiments:list")

        return reverse("core:home")


class AccountLogoutView(LogoutView):
    pass


class AccountPasswordResetView(BootstrapFormMixin, PasswordResetView):
    """Request a password-reset email for an active account."""

    template_name = "accounts/password_reset_form.html"
    email_template_name = "accounts/password_reset_email.html"
    subject_template_name = "accounts/password_reset_subject.txt"
    success_url = reverse_lazy("accounts:password_reset_done")


class AccountPasswordResetDoneView(PasswordResetDoneView):
    """Confirm that a password-reset request was processed."""

    template_name = "accounts/password_reset_done.html"


class AccountPasswordResetConfirmView(
    BootstrapFormMixin,
    PasswordResetConfirmView,
):
    """Validate a reset token and accept a new password."""

    template_name = "accounts/password_reset_confirm.html"
    success_url = reverse_lazy("accounts:password_reset_complete")


class AccountPasswordResetCompleteView(PasswordResetCompleteView):
    """Confirm that the account password was changed."""

    template_name = "accounts/password_reset_complete.html"
