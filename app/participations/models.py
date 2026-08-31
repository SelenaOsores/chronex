import uuid
from django.core.exceptions import ValidationError
from django.db import models
from django.utils import timezone

from core.choices import ParticipationStatus, VariableType
from experiments.models import Experiment, Variable, VariableOption


class Participation(models.Model):
    experiment = models.ForeignKey(
        Experiment,
        on_delete=models.CASCADE,
        related_name="participations",
    )
    start_time = models.DateTimeField(default=timezone.now)
    end_time = models.DateTimeField(blank=True, null=True)
    status = models.CharField(
        max_length=20,
        choices=ParticipationStatus.choices,
        default=ParticipationStatus.INCOMPLETE,
    )
    included = models.BooleanField(default=False)
    exclusion_reason = models.TextField(blank=True, null=True)
    browser_token = models.UUIDField(
        default=uuid.uuid4,
        editable=False,
    )

    class Meta:
        ordering = ["-start_time"]
        indexes = [
            models.Index(
                fields=["experiment", "status", "included"],
                name="participation_exp_status_idx",
            ),
            models.Index(
                fields=["experiment", "browser_token"],
                name="participation_browser_idx",
            ),
            models.Index(fields=["start_time"], name="participation_start_idx"),
        ]
        constraints = [
            models.CheckConstraint(
                condition=models.Q(end_time__isnull=True)
                | models.Q(end_time__gte=models.F("start_time")),
                name="participation_end_after_start",
            ),
            models.CheckConstraint(
                condition=models.Q(status=ParticipationStatus.COMPLETED)
                | models.Q(included=False),
                name="only_completed_participation_included",
            ),
            models.UniqueConstraint(
                fields=["experiment", "browser_token"],
                condition=models.Q(status=ParticipationStatus.COMPLETED),
                name="unique_completed_browser_per_experiment",
            ),
        ]

    def clean(self):
        super().clean()
        errors = {}

        if self.end_time and self.start_time and self.end_time < self.start_time:
            errors["end_time"] = "End time must be later than or equal to start time."

        if self.status == ParticipationStatus.INCOMPLETE:
            if self.included:
                errors["included"] = "An incomplete participation cannot be included."
            if self.exclusion_reason:
                errors["exclusion_reason"] = (
                    "Incomplete participations are excluded automatically and need no reason."
                )

        if self.status == ParticipationStatus.COMPLETED:
            if self.end_time is None:
                errors["end_time"] = (
                    "End time is required for a completed participation."
                )

            if not self.included and not self.exclusion_reason:
                errors["exclusion_reason"] = (
                    "An exclusion reason is required for a completed excluded participation."
                )
            if self.included and self.exclusion_reason:
                errors["exclusion_reason"] = (
                    "An included participation cannot have an exclusion reason."
                )

        if errors:
            raise ValidationError(errors)

    def save(self, *args, **kwargs):
        self.full_clean()
        return super().save(*args, **kwargs)

    def __str__(self):
        return f"{self.experiment.name} - Participation #{self.pk or 'new'}"


class VariableResponse(models.Model):
    participation = models.ForeignKey(
        Participation,
        on_delete=models.CASCADE,
        related_name="variable_responses",
    )
    variable = models.ForeignKey(
        Variable,
        on_delete=models.PROTECT,
        related_name="responses",
    )
    variable_option = models.ForeignKey(
        VariableOption,
        on_delete=models.PROTECT,
        related_name="responses",
        blank=True,
        null=True,
    )
    numeric_value = models.DecimalField(
        max_digits=10,
        decimal_places=2,
        blank=True,
        null=True,
    )
    boolean_value = models.BooleanField(blank=True, null=True)
    selected_options = models.ManyToManyField(
        VariableOption,
        through="VariableResponseOption",
        related_name="multiple_choice_responses",
        blank=True,
    )

    class Meta:
        ordering = ["participation", "variable__order"]
        constraints = [
            models.UniqueConstraint(
                fields=["participation", "variable"],
                name="unique_response_per_participation_variable",
            ),
            models.CheckConstraint(
                condition=(
                    (
                        models.Q(numeric_value__isnull=True)
                        & models.Q(boolean_value__isnull=True)
                        & models.Q(variable_option__isnull=True)
                    )
                    |
                    (
                    models.Q(numeric_value__isnull=False)
                    & models.Q(boolean_value__isnull=True)
                    & models.Q(variable_option__isnull=True)
                    )
                    | (
                    models.Q(numeric_value__isnull=True)
                    & models.Q(boolean_value__isnull=False)
                    & models.Q(variable_option__isnull=True)
                    )
                    | (
                    models.Q(numeric_value__isnull=True)
                    & models.Q(boolean_value__isnull=True)
                    & models.Q(variable_option__isnull=False)
                    )
                ),
                name="variable_response_at_most_one_scalar_value",
            ),
        ]

    def clean(self):
        super().clean()
        if not self.participation_id or not self.variable_id:
            return

        errors = {}
        if self.variable.experiment_id != self.participation.experiment_id:
            errors["variable"] = (
                "The variable must belong to the participation's experiment."
            )

        values_present = sum(
            value is not None
            for value in (self.numeric_value, self.boolean_value, self.variable_option_id)
        )
        if (
            self.variable.type == VariableType.MULTIPLE_CHOICE
            and values_present != 0
        ):
            errors["__all__"] = (
                "Multiple-choice responses cannot contain a scalar value."
            )
        elif (
            self.variable.type != VariableType.MULTIPLE_CHOICE
            and values_present != 1
        ):
            errors["__all__"] = "Exactly one response value must be provided."

        if self.variable.type == VariableType.NUMERIC and self.numeric_value is None:
            errors["numeric_value"] = "A numeric value is required for this variable."
        elif self.variable.type == VariableType.BOOLEAN and self.boolean_value is None:
            errors["boolean_value"] = "A boolean value is required for this variable."
        elif self.variable.type == VariableType.SINGLE_CHOICE:
            if self.variable_option_id is None:
                errors["variable_option"] = "An option is required for this variable."
            elif self.variable_option.variable_id != self.variable_id:
                errors["variable_option"] = (
                    "The selected option must belong to the answered variable."
                )

        if self.variable.type != VariableType.NUMERIC and self.numeric_value is not None:
            errors["numeric_value"] = "This variable does not accept numeric values."
        if self.variable.type != VariableType.BOOLEAN and self.boolean_value is not None:
            errors["boolean_value"] = "This variable does not accept boolean values."
        if self.variable.type != VariableType.SINGLE_CHOICE and self.variable_option_id:
            errors["variable_option"] = "This variable does not accept options."

        if errors:
            raise ValidationError(errors)

    def save(self, *args, **kwargs):
        self.full_clean()
        return super().save(*args, **kwargs)

    def __str__(self):
        return f"Participation #{self.participation_id} - {self.variable.name}"


class VariableResponseOption(models.Model):
    """Normalized selection belonging to a multiple-choice response."""

    response = models.ForeignKey(
        VariableResponse,
        on_delete=models.CASCADE,
        related_name="option_selections",
    )
    option = models.ForeignKey(
        VariableOption,
        on_delete=models.PROTECT,
        related_name="multiple_choice_selections",
    )

    class Meta:
        ordering = ["option__order", "option_id"]
        constraints = [
            models.UniqueConstraint(
                fields=["response", "option"],
                name="unique_option_per_multiple_choice_response",
            ),
        ]

    def clean(self):
        super().clean()
        if not self.response_id or not self.option_id:
            return

        errors = {}
        if self.response.variable.type != VariableType.MULTIPLE_CHOICE:
            errors["response"] = (
                "Selected options are only valid for multiple-choice responses."
            )
        if self.option.variable_id != self.response.variable_id:
            errors["option"] = (
                "The selected option must belong to the answered variable."
            )
        if (
            self.option.variable.experiment_id
            != self.response.participation.experiment_id
        ):
            errors["option"] = (
                "The selected option must belong to the participation's "
                "experiment."
            )
        if errors:
            raise ValidationError(errors)

    def save(self, *args, **kwargs):
        self.full_clean()
        return super().save(*args, **kwargs)

    def __str__(self):
        return f"{self.response} - {self.option.value}"
