"""Services for recording audit events."""

from django.core.exceptions import ValidationError

from .models import AuditAction, AuditEvent


def record_audit_event(
    *,
    action,
    request=None,
    actor=None,
    experiment=None,
    participation=None,
    metadata=None,
    use_request_user=True,
):
    """Validate, create, and return one audit event."""

    if action not in AuditAction.values:
        raise ValidationError({"action": "Unknown audit action."})
    if metadata is not None and not isinstance(metadata, dict):
        raise ValidationError({"metadata": "Metadata must be a dictionary."})

    if request is not None and actor is None and use_request_user:
        request_user = getattr(request, "user", None)
        if request_user is not None and request_user.is_authenticated:
            actor = request_user

    if participation is not None and experiment is None:
        experiment = participation.experiment

    actor_identifier = actor.email if actor is not None else ""
    ip_address = (
        request.META.get("REMOTE_ADDR") if request is not None else None
    )

    return AuditEvent.objects.create(
        action=action,
        actor=actor,
        actor_identifier=actor_identifier,
        experiment=experiment,
        participation=participation,
        ip_address=ip_address,
        metadata={} if metadata is None else dict(metadata),
    )
