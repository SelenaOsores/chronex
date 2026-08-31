import uuid

from django.conf import settings
from django.core.exceptions import ValidationError
from django.db import models
from django.utils import timezone

from core.choices import ExperimentStatus, VariableType
from core.validators import validate_non_negative, validate_positive


CLOSING_DATE_FUTURE_ERROR = (
    "La fecha de cierre debe ser posterior al momento actual."
)
PUBLISHED_CLOSING_DATE_EXTENSION_ERROR = (
    "Después de publicar, la fecha de cierre solo puede ampliarse."
)
PUBLISHED_PARTICIPANT_LIMIT_INCREASE_ERROR = (
    "Después de publicar, el límite de participantes solo puede aumentarse."
)
PARTICIPANT_LIMIT_BELOW_COUNT_ERROR = (
    "El límite de participantes no puede ser menor que la cantidad de "
    "participaciones existentes."
)


class Experiment(models.Model):
    researcher = models.ForeignKey(
        settings.AUTH_USER_MODEL,
        on_delete=models.PROTECT,
        related_name="experiments",
    )
    name = models.CharField(max_length=150)
    description = models.TextField(blank=True, null=True)
    status = models.CharField(
        max_length=20,
        choices=ExperimentStatus.choices,
        default=ExperimentStatus.DRAFT,
        db_index=True,
    )
    created_at = models.DateTimeField(auto_now_add=True)
    updated_at = models.DateTimeField(auto_now=True)
    activation_date = models.DateTimeField(blank=True, null=True)
    completion_date = models.DateTimeField(blank=True, null=True)
    consolidation_date = models.DateTimeField(blank=True, null=True)
    closing_date = models.DateTimeField(blank=True, null=True, db_index=True)
    participant_limit = models.PositiveIntegerField(blank=True, null=True)
    practice_attempts = models.PositiveSmallIntegerField(
        default=0,
        validators=[validate_non_negative],
    )
    official_attempts = models.PositiveSmallIntegerField(
        validators=[validate_positive],
    )
    min_wait_time_ms = models.PositiveIntegerField(
        validators=[validate_positive],
    )
    max_wait_time_ms = models.PositiveIntegerField(
        validators=[validate_positive],
    )
    minimum_valid_reaction_time_ms = models.PositiveIntegerField(
        default=100,
        validators=[validate_non_negative],
        help_text="Minimum reaction time (ms) considered valid.",
    )

    maximum_valid_reaction_time_ms = models.PositiveIntegerField(
        default=1500,
        validators=[validate_non_negative],
        help_text="Maximum reaction time (ms) considered valid.",
    )
    show_average = models.BooleanField(default=False)
    show_median = models.BooleanField(default=False)
    show_minimum = models.BooleanField(default=False)
    show_maximum = models.BooleanField(default=False)
    show_valid_attempts = models.BooleanField(default=False)
    show_invalid_attempts = models.BooleanField(default=False)
    public_token = models.UUIDField(default=uuid.uuid4, unique=True, editable=False)

    class Meta:
        ordering = ["-created_at"]
        indexes = [
            models.Index(fields=["researcher", "status"], name="experiment_owner_status_idx"),
        ]
        constraints = [
            models.CheckConstraint(
                condition=models.Q(practice_attempts__gte=0),
                name="experiment_practice_attempts_gte_0",
            ),
            models.CheckConstraint(
                condition=models.Q(official_attempts__gt=0),
                name="experiment_official_attempts_gt_0",
            ),
            models.CheckConstraint(
                condition=models.Q(min_wait_time_ms__gt=0),
                name="experiment_min_wait_gt_0",
            ),
            models.CheckConstraint(
                condition=models.Q(max_wait_time_ms__gte=models.F("min_wait_time_ms")),
                name="experiment_wait_range_valid",
            ),
            models.CheckConstraint(
                condition=models.Q(participant_limit__isnull=True)
                | models.Q(participant_limit__gt=0),
                name="experiment_participant_limit_gt_0",
            ),
            models.CheckConstraint(
                condition=models.Q(
                    maximum_valid_reaction_time_ms__gte=models.F(
                        "minimum_valid_reaction_time_ms"
                    )
                ),
                name="experiment_valid_reaction_time_range",
            ),
        ]

    def clean(self):
        super().clean()
        errors = {}
        if self.closing_date is not None:
            if timezone.is_naive(self.closing_date):
                self.closing_date = timezone.make_aware(
                    self.closing_date,
                    timezone.get_current_timezone(),
                )
            if (
                self.closing_date <= timezone.now()
                and not self._has_unchanged_historical_closing_date()
            ):
                errors["closing_date"] = CLOSING_DATE_FUTURE_ERROR
        if (
            self.minimum_valid_reaction_time_ms
            > self.maximum_valid_reaction_time_ms
        ):
            errors["maximum_valid_reaction_time_ms"] = (
                "Maximum valid reaction time must be greater than or equal to the minimum."
            )
        if (
            self.min_wait_time_ms is not None
            and self.max_wait_time_ms is not None
            and self.max_wait_time_ms <= self.min_wait_time_ms
        ):
            errors["max_wait_time_ms"] = (
                "Maximum wait time must be greater than minimum wait time."
            )
        if (
            self.activation_date is not None
            and self.closing_date is not None
            and self.closing_date
            <= self._as_aware_datetime(self.activation_date)
        ):
            errors["closing_date"] = CLOSING_DATE_FUTURE_ERROR
        if errors:
            raise ValidationError(errors)

    @staticmethod
    def _as_aware_datetime(value):
        if timezone.is_naive(value):
            return timezone.make_aware(
                value,
                timezone.get_current_timezone(),
            )
        return value

    def _has_unchanged_historical_closing_date(self):
        """Preserve a stored past date through forward lifecycle transitions."""

        if self._state.adding or self.pk is None:
            return False

        original = (
            type(self)
            ._default_manager.filter(pk=self.pk)
            .values("closing_date", "status")
            .first()
        )
        if original is None or original["closing_date"] is None:
            return False

        closing_date_is_unchanged = (
            self._as_aware_datetime(original["closing_date"])
            == self.closing_date
        )
        forward_transitions = {
            (ExperimentStatus.ACTIVE, ExperimentStatus.FINISHED),
            (ExperimentStatus.FINISHED, ExperimentStatus.CONSOLIDATED),
            (ExperimentStatus.CONSOLIDATED, ExperimentStatus.ARCHIVED),
            (ExperimentStatus.ARCHIVED, ExperimentStatus.CONSOLIDATED),
        }
        status_preserves_history = (
            original["status"] == self.status
            or (original["status"], self.status) in forward_transitions
        )
        return closing_date_is_unchanged and status_preserves_history

    def save(self, *args, **kwargs):
        self.full_clean()
        super().save(*args, **kwargs)
    def __str__(self):
        return f"{self.name} ({self.get_status_display()})"


class Variable(models.Model):
    experiment = models.ForeignKey(
        Experiment,
        on_delete=models.CASCADE,
        related_name="variables",
    )
    name = models.CharField(max_length=100)
    description = models.TextField(blank=True, null=True)
    type = models.CharField(max_length=20, choices=VariableType.choices)
    order = models.PositiveSmallIntegerField(validators=[validate_positive])

    class Meta:
        ordering = ["order", "id"]
        constraints = [
            models.CheckConstraint(
                condition=models.Q(order__gte=1),
                name="variable_order_gte_1",
            ),
            models.UniqueConstraint(
                fields=["experiment", "order"],
                name="unique_variable_order_per_experiment",
            ),
            models.UniqueConstraint(
                fields=["experiment", "name"],
                name="unique_variable_name_per_experiment",
            ),
            
        ]

    def __str__(self):
        return f"{self.experiment.name} - {self.name}"


class VariableOption(models.Model):
    variable = models.ForeignKey(
        Variable,
        on_delete=models.CASCADE,
        related_name="options",
    )
    value = models.CharField(max_length=100)
    order = models.PositiveSmallIntegerField(validators=[validate_positive])

    class Meta:
        ordering = ["order", "id"]
        constraints = [
            models.CheckConstraint(
                condition=models.Q(order__gte=1),
                name="variable_option_order_gte_1",
            ),
            models.UniqueConstraint(
                fields=["variable", "order"],
                name="unique_option_order_per_variable",
            ),
            models.UniqueConstraint(
                fields=["variable", "value"],
                name="unique_option_value_per_variable",
            ),
        ]

    def clean(self):
        super().clean()
        choice_types = {
            VariableType.SINGLE_CHOICE,
            VariableType.MULTIPLE_CHOICE,
        }
        if self.variable_id and self.variable.type not in choice_types:
            raise ValidationError(
                {
                    "variable": (
                        "Options are only allowed for single-choice or "
                        "multiple-choice variables."
                    )
                }
            )
    def save(self, *args, **kwargs):
        self.full_clean()
        super().save(*args, **kwargs)
    def __str__(self):
        return f"{self.variable.name} - {self.value}"
