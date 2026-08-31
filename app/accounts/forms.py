from django import forms
from django.contrib.auth.forms import AuthenticationForm
from django.contrib.auth.password_validation import validate_password

from core.choices import UserRole

from .models import User


class AccountAuthenticationForm(AuthenticationForm):
    """Authentication form styled for the public login page."""

    def __init__(self, *args, **kwargs):
        super().__init__(*args, **kwargs)

        self.fields["username"].label = "Correo electrónico"
        self.fields["username"].widget.attrs.update(
            {
                "class": "form-control",
                "autocomplete": "email",
                "autofocus": True,
            }
        )
        self.fields["password"].widget.attrs.update(
            {
                "class": "form-control",
                "autocomplete": "current-password",
            }
        )


class AccountAdminCreationForm(forms.ModelForm):
    """Create role-based accounts without individual Django permissions."""

    password1 = forms.CharField(
        label="Contraseña",
        widget=forms.PasswordInput,
    )
    password2 = forms.CharField(
        label="Confirmar contraseña",
        widget=forms.PasswordInput,
    )

    class Meta:
        model = User
        fields = ("email", "first_name", "last_name", "role", "is_active")

    def clean_password2(self):
        password1 = self.cleaned_data.get("password1")
        password2 = self.cleaned_data.get("password2")

        if password1 and password2 and password1 != password2:
            raise forms.ValidationError("Las contraseñas no coinciden.")

        if password2:
            validate_password(password2, self.instance)

        return password2

    def save(self, commit=True):
        user = super().save(commit=False)
        user.is_superuser = False
        user.set_password(self.cleaned_data["password1"])

        if commit:
            user.save()

        return user


class AccountAdminChangeForm(forms.ModelForm):
    """Edit identity, role, status, and technical superuser access."""

    class Meta:
        model = User
        fields = (
            "email",
            "first_name",
            "last_name",
            "role",
            "is_active",
            "is_superuser",
        )

    def clean(self):
        cleaned_data = super().clean()
        if cleaned_data.get("role") == UserRole.RESEARCHER:
            cleaned_data["is_superuser"] = False
            self.instance.is_superuser = False
        return cleaned_data
