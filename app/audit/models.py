"""Persistence models for application audit events."""

from django.conf import settings
from django.db import models


class AuditAction(models.TextChoices):
    """Actions supported by the audit infrastructure."""

    EXPERIMENT_CREATED = "EXPERIMENT_CREATED", "Experiment created"
    EXPERIMENT_UPDATED = "EXPERIMENT_UPDATED", "Experiment updated"
    EXPERIMENT_STATUS_CHANGED = (
        "EXPERIMENT_STATUS_CHANGED",
        "Experiment status changed",
    )
    PARTICIPATION_STARTED = "PARTICIPATION_STARTED", "Participation started"
    PARTICIPATION_COMPLETED = (
        "PARTICIPATION_COMPLETED",
        "Participation completed",
    )
    EXPORT_GENERATED = "EXPORT_GENERATED", "Export generated"
    USER_CREATED = "USER_CREATED", "User created"
    USER_UPDATED = "USER_UPDATED", "User updated"
    USER_STATUS_CHANGED = "USER_STATUS_CHANGED", "User status changed"


class AuditEvent(models.Model):
    """An immutable record of one relevant application action."""

    action = models.CharField(
        max_length=40,
        choices=AuditAction.choices,
        db_index=True,
    )
    actor = models.ForeignKey(
        settings.AUTH_USER_MODEL,
        null=True,
        blank=True,
        on_delete=models.SET_NULL,
        related_name="audit_events",
    )
    actor_identifier = models.EmailField(blank=True, default="")
    experiment = models.ForeignKey(
        "experiments.Experiment",
        null=True,
        blank=True,
        on_delete=models.SET_NULL,
        related_name="audit_events",
    )
    participation = models.ForeignKey(
        "participations.Participation",
        null=True,
        blank=True,
        on_delete=models.SET_NULL,
        related_name="audit_events",
    )
    ip_address = models.GenericIPAddressField(null=True, blank=True)
    metadata = models.JSONField(default=dict, blank=True)
    created_at = models.DateTimeField(auto_now_add=True, db_index=True)

    class Meta:
        ordering = ("-created_at", "-pk")
        verbose_name = "audit event"
        verbose_name_plural = "audit events"

    def __str__(self):
        created_at = self.created_at.isoformat() if self.created_at else "unsaved"
        return f"{self.action} at {created_at}"
