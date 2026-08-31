"""Persistence models for individual statistical analysis results."""

from django.core.exceptions import ValidationError
from django.db import models

from participations.models import Participation


class AnalysisResult(models.Model):
    """Statistical summary calculated for one participation."""

    participation = models.OneToOneField(
        Participation,
        on_delete=models.CASCADE,
        related_name="analysis_result",
    )
    total_attempts = models.PositiveIntegerField(default=0)
    valid_attempts = models.PositiveIntegerField(default=0)
    correct_attempts = models.PositiveIntegerField(default=0)
    incorrect_attempts = models.PositiveIntegerField(default=0)
    mean_reaction_time_ms = models.FloatField(blank=True, null=True)
    median_reaction_time_ms = models.FloatField(blank=True, null=True)
    standard_deviation_ms = models.FloatField(blank=True, null=True)
    minimum_reaction_time_ms = models.PositiveIntegerField(blank=True, null=True)
    maximum_reaction_time_ms = models.PositiveIntegerField(blank=True, null=True)
    calculated_at = models.DateTimeField(auto_now=True)

    class Meta:
        verbose_name = "analysis result"
        verbose_name_plural = "analysis results"
        ordering = ["-calculated_at", "id"]
        indexes = [
            models.Index(fields=["calculated_at"], name="analysis_result_calculated_idx"),
        ]
        constraints = [
            models.CheckConstraint(
                condition=models.Q(valid_attempts__lte=models.F("total_attempts")),
                name="analysis_valid_attempts_lte_total",
            ),
            models.CheckConstraint(
                condition=models.Q(
                    valid_attempts=models.F("correct_attempts")
                    + models.F("incorrect_attempts")
                ),
                name="analysis_outcomes_equal_valid",
            ),
            models.CheckConstraint(
                condition=models.Q(mean_reaction_time_ms__isnull=True)
                | models.Q(mean_reaction_time_ms__gte=0),
                name="analysis_mean_gte_0",
            ),
            models.CheckConstraint(
                condition=models.Q(median_reaction_time_ms__isnull=True)
                | models.Q(median_reaction_time_ms__gte=0),
                name="analysis_median_gte_0",
            ),
            models.CheckConstraint(
                condition=models.Q(standard_deviation_ms__isnull=True)
                | models.Q(standard_deviation_ms__gte=0),
                name="analysis_std_dev_gte_0",
            ),
            models.CheckConstraint(
                condition=models.Q(minimum_reaction_time_ms__isnull=True)
                | models.Q(minimum_reaction_time_ms__gte=0),
                name="analysis_minimum_gte_0",
            ),
            models.CheckConstraint(
                condition=models.Q(maximum_reaction_time_ms__isnull=True)
                | models.Q(maximum_reaction_time_ms__gte=0),
                name="analysis_maximum_gte_0",
            ),
            models.CheckConstraint(
                condition=models.Q(minimum_reaction_time_ms__isnull=True)
                | models.Q(maximum_reaction_time_ms__isnull=True)
                | models.Q(
                    minimum_reaction_time_ms__lte=models.F(
                        "maximum_reaction_time_ms"
                    )
                ),
                name="analysis_minimum_lte_maximum",
            ),
        ]

    def clean(self):
        """Validate attempt totals and conditional statistical values."""

        super().clean()
        errors = {}

        if self.valid_attempts > self.total_attempts:
            errors["valid_attempts"] = "Valid attempts cannot exceed total attempts."

        if self.correct_attempts + self.incorrect_attempts != self.valid_attempts:
            errors["valid_attempts"] = (
                "Correct and incorrect attempts must add up to valid attempts."
            )

        if (
            self.minimum_reaction_time_ms is not None
            and self.maximum_reaction_time_ms is not None
            and self.minimum_reaction_time_ms > self.maximum_reaction_time_ms
        ):
            errors["maximum_reaction_time_ms"] = (
                "Maximum reaction time must be at least the minimum reaction time."
            )

        statistics = {
            "mean_reaction_time_ms": self.mean_reaction_time_ms,
            "median_reaction_time_ms": self.median_reaction_time_ms,
            "standard_deviation_ms": self.standard_deviation_ms,
            "minimum_reaction_time_ms": self.minimum_reaction_time_ms,
            "maximum_reaction_time_ms": self.maximum_reaction_time_ms,
        }
        for field_name, value in statistics.items():
            if value is not None and value < 0:
                errors[field_name] = "Statistical values cannot be negative."

        if self.valid_attempts == 0:
            for field_name, value in statistics.items():
                if value is not None:
                    errors[field_name] = (
                        "Statistical values must be empty when there are no valid attempts."
                    )
        else:
            required_statistics = (
                "mean_reaction_time_ms",
                "median_reaction_time_ms",
                "minimum_reaction_time_ms",
                "maximum_reaction_time_ms",
            )
            for field_name in required_statistics:
                if statistics[field_name] is None:
                    errors[field_name] = (
                        "This statistical value is required when valid attempts exist."
                    )

        if errors:
            raise ValidationError(errors)

    def save(self, *args, **kwargs):
        """Validate the complete result before every save operation."""

        self.full_clean()
        return super().save(*args, **kwargs)

    def __str__(self):
        return f"Analysis for Participation #{self.participation_id}"
