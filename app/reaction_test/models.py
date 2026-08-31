"""Persistence model for reaction-test attempts."""

from django.core.exceptions import ValidationError
from django.db import models

from core.validators import validate_positive
from participations.models import Participation

class AttemptPhase(models.TextChoices):
    PRACTICE = "PRACTICE", "Practice"
    OFFICIAL = "OFFICIAL", "Official"


class ReactionAttempt(models.Model):
    """A single stimulus and response recorded during a participation."""
    
    participation = models.ForeignKey(
        Participation,
        on_delete=models.CASCADE,
        related_name="reaction_attempts",
    )
    stimulus_number = models.PositiveIntegerField(validators=[validate_positive])
    expected_response = models.CharField(max_length=100)
    participant_response = models.CharField(max_length=100)
    reaction_time_ms = models.PositiveIntegerField(validators=[validate_positive])
    correct = models.BooleanField()
    started_at = models.DateTimeField()
    responded_at = models.DateTimeField()
    phase = models.CharField(
        max_length=10,
        choices=AttemptPhase.choices,
        default=AttemptPhase.OFFICIAL,
    )

    is_valid = models.BooleanField(default=True)
    class Meta:
        verbose_name = "reaction attempt"
        verbose_name_plural = "reaction attempts"
        ordering = ["participation", "stimulus_number", "id"]
        indexes = [
            models.Index(
                fields=["participation", "stimulus_number"],
                name="reaction_attempt_part_stim_idx",
            ),
            models.Index(fields=["correct"], name="reaction_attempt_correct_idx"),
            models.Index(
                fields=["stimulus_number"],
                name="reaction_attempt_stimulus_idx",
            ),
        ]
        constraints = [
            models.CheckConstraint(
                condition=models.Q(reaction_time_ms__gt=0),
                name="reaction_attempt_time_gt_0",
            ),
            models.CheckConstraint(
                condition=models.Q(stimulus_number__gt=0),
                name="reaction_attempt_stimulus_gt_0",
            ),
            models.CheckConstraint(
                condition=models.Q(responded_at__gte=models.F("started_at")),
                name="reaction_attempt_response_after_start",
            ),
        ]

    def clean(self):
        """Validate timing and positive numeric values before persistence."""

        super().clean()
        errors = {}

        if self.reaction_time_ms is not None and self.reaction_time_ms <= 0:
            errors["reaction_time_ms"] = "Reaction time must be greater than zero."
        if self.stimulus_number is not None and self.stimulus_number < 1:
            errors["stimulus_number"] = "Stimulus number must be at least one."
        if self.started_at and self.responded_at and self.responded_at < self.started_at:
            errors["responded_at"] = "Response time cannot be earlier than start time."

        if errors:
            raise ValidationError(errors)

    def save(self, *args, **kwargs):
        """Validate the complete model before every save operation."""

        self.full_clean()
        return super().save(*args, **kwargs)

    def __str__(self):
        return (
            f"Participation #{self.participation_id} - "
            f"Stimulus #{self.stimulus_number}"
        )
