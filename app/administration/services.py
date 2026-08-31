"""Transactional services for functional researcher administration."""

from django.contrib.auth import get_user_model
from django.contrib.auth.password_validation import validate_password
from django.core.exceptions import PermissionDenied, ValidationError
from django.db import transaction

from audit.models import AuditAction
from audit.services import record_audit_event
from core.choices import UserRole


User = get_user_model()


def _validate_admin_actor(actor):
    """Reject missing, inactive, or non-administrator actors."""

    if (
        actor is None
        or not getattr(actor, "pk", None)
        or not User.objects.filter(
            pk=actor.pk,
            is_active=True,
            role=UserRole.ADMIN,
        ).exists()
    ):
        raise PermissionDenied("An active administrator is required.")


def _locked_researcher(target):
    """Return a locked researcher, never an administrator account."""

    target_pk = getattr(target, "pk", target)
    try:
        return User.objects.select_for_update().get(
            pk=target_pk,
            role=UserRole.RESEARCHER,
        )
    except User.DoesNotExist as exc:
        raise PermissionDenied(
            "Only researcher accounts may be administered."
        ) from exc


@transaction.atomic
def create_researcher(
    *,
    actor,
    first_name,
    last_name,
    email,
    password,
    request=None,
):
    """Create an active researcher and audit the successful operation."""

    _validate_admin_actor(actor)
    normalized_email = User.objects.normalize_email(email).lower()
    candidate = User(
        first_name=first_name,
        last_name=last_name,
        email=normalized_email,
        role=UserRole.RESEARCHER,
        is_active=True,
        is_superuser=False,
    )
    validate_password(password, candidate)
    researcher = User.objects.create_user(
        first_name=first_name,
        last_name=last_name,
        email=normalized_email,
        password=password,
        role=UserRole.RESEARCHER,
        is_active=True,
        is_superuser=False,
    )
    record_audit_event(
        action=AuditAction.USER_CREATED,
        request=request,
        actor=actor,
        metadata={
            "target_user_id": researcher.pk,
            "target_email": researcher.email,
        },
    )
    return researcher


@transaction.atomic
def update_researcher(
    *,
    actor,
    target,
    first_name,
    last_name,
    email,
    request=None,
):
    """Update researcher identity while preserving all privileges."""

    _validate_admin_actor(actor)
    researcher = _locked_researcher(target)
    normalized_email = User.objects.normalize_email(email).lower()
    proposed = {
        "first_name": first_name,
        "last_name": last_name,
        "email": normalized_email,
    }
    changed_fields = [
        field for field, value in proposed.items()
        if getattr(researcher, field) != value
    ]
    for field, value in proposed.items():
        setattr(researcher, field, value)
    researcher.role = UserRole.RESEARCHER
    researcher.is_superuser = False
    researcher.save()
    if changed_fields:
        record_audit_event(
            action=AuditAction.USER_UPDATED,
            request=request,
            actor=actor,
            metadata={
                "target_user_id": researcher.pk,
                "target_email": researcher.email,
                "changed_fields": changed_fields,
            },
        )
    return researcher


@transaction.atomic
def set_researcher_active_state(
    *,
    actor,
    target,
    is_active,
    request=None,
):
    """Activate or logically deactivate one researcher account."""

    _validate_admin_actor(actor)
    researcher = _locked_researcher(target)
    if actor.pk == researcher.pk and not is_active:
        raise ValidationError(
            "An administrator cannot deactivate their own account."
        )
    previous_state = researcher.is_active
    requested_state = bool(is_active)
    if previous_state == requested_state:
        return researcher
    researcher.is_active = requested_state
    researcher.role = UserRole.RESEARCHER
    researcher.is_superuser = False
    researcher.save()
    record_audit_event(
        action=AuditAction.USER_STATUS_CHANGED,
        request=request,
        actor=actor,
        metadata={
            "target_user_id": researcher.pk,
            "target_email": researcher.email,
            "from_active": previous_state,
            "to_active": requested_state,
        },
    )
    return researcher
