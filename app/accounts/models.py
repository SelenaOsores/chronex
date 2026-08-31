from django.contrib.auth.base_user import AbstractBaseUser, BaseUserManager
from django.contrib.auth.models import PermissionsMixin
from django.core.exceptions import ValidationError
from django.db import models
from django.utils import timezone

from core.choices import UserRole


class UserManager(BaseUserManager):
    use_in_migrations = True

    def _create_user(self, email, password, **extra_fields):
        if not email:
            raise ValueError("The email address is required.")

        role = extra_fields.get("role", UserRole.RESEARCHER)
        expected_is_staff = role == UserRole.ADMIN
        supplied_is_staff = extra_fields.pop("is_staff", expected_is_staff)
        if supplied_is_staff is not expected_is_staff:
            raise ValueError("is_staff must match the selected role.")

        email = self.normalize_email(email).lower()
        user = self.model(email=email, **extra_fields)
        user.set_password(password)
        user.save(using=self._db)
        return user

    def create_user(self, email, password=None, **extra_fields):
        extra_fields.setdefault("role", UserRole.RESEARCHER)
        extra_fields.setdefault("is_active", True)
        extra_fields.setdefault("is_superuser", False)
        return self._create_user(email, password, **extra_fields)

    def create_superuser(self, email, password=None, **extra_fields):
        extra_fields.setdefault("role", UserRole.ADMIN)
        extra_fields.setdefault("is_active", True)
        extra_fields.setdefault("is_superuser", True)
        extra_fields.setdefault("is_staff", True)

        if extra_fields.get("role") != UserRole.ADMIN:
            raise ValueError("A superuser must have the ADMIN role.")
        if extra_fields.get("is_superuser") is not True:
            raise ValueError("A superuser must have is_superuser=True.")
        if extra_fields.get("is_staff") is not True:
            raise ValueError("A superuser must have is_staff=True.")

        return self._create_user(email, password, **extra_fields)


class User(AbstractBaseUser, PermissionsMixin):
    first_name = models.CharField(max_length=100)
    last_name = models.CharField(max_length=100)
    email = models.EmailField(unique=True)
    role = models.CharField(
        max_length=20,
        choices=UserRole.choices,
        default=UserRole.RESEARCHER,
    )
    is_active = models.BooleanField(default=True)
    date_joined = models.DateTimeField(default=timezone.now)

    objects = UserManager()

    USERNAME_FIELD = "email"
    REQUIRED_FIELDS = ["first_name", "last_name"]

    class Meta:
        ordering = ["last_name", "first_name", "email"]
        verbose_name = "usuario"
        verbose_name_plural = "usuarios"

    @property
    def is_staff(self):
        """Derive Django Admin access from the business role."""

        return self.role == UserRole.ADMIN

    def clean(self):
        super().clean()
        self.email = self.__class__.objects.normalize_email(self.email).lower()
        if self.is_superuser and self.role != UserRole.ADMIN:
            raise ValidationError(
                {"role": "A superuser must have the ADMIN role."}
            )

    def save(self, *args, **kwargs):
        """Validate role and privilege coherence before persistence."""

        self.full_clean()
        return super().save(*args, **kwargs)

    def has_perm(self, perm, obj=None):
        """Grant Django permissions from the ADMIN role, not assignments."""

        return self.is_active and self.role == UserRole.ADMIN

    def has_module_perms(self, app_label):
        """Expose Django Admin modules only to active administrators."""

        return self.is_active and self.role == UserRole.ADMIN

    def get_full_name(self):
        return f"{self.first_name} {self.last_name}".strip()

    def get_short_name(self):
        return self.first_name

    def __str__(self):
        return self.email
