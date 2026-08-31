"""Write services for experiment lifecycle operations."""

from datetime import datetime

from django.core.exceptions import PermissionDenied, ValidationError
from django.db import transaction
from django.utils import timezone

from accounts.models import User
from audit.models import AuditAction
from audit.services import record_audit_event
from core.choices import (
    ExperimentStatus,
    ParticipationStatus,
    UserRole,
    VariableType,
)
from participations.models import Participation

from .models import (
    CLOSING_DATE_FUTURE_ERROR,
    PARTICIPANT_LIMIT_BELOW_COUNT_ERROR,
    PUBLISHED_CLOSING_DATE_EXTENSION_ERROR,
    PUBLISHED_PARTICIPANT_LIMIT_INCREASE_ERROR,
    Experiment,
    Variable,
    VariableOption,
)


def _validate_researcher_actor(actor: User, *, operation: str) -> None:
    if (
        actor is None
        or actor.pk is None
        or not actor.is_active
        or actor.role != UserRole.RESEARCHER
    ):
        raise PermissionDenied(
            f"Only active researchers can {operation}."
        )


def _validate_ownership(
    experiment: Experiment,
    actor: User,
    *,
    operation: str,
) -> None:
    if experiment.researcher_id != actor.pk:
        raise PermissionDenied(
            f"Researchers can {operation} only their own experiments."
        )


def _require_draft_configuration(
    experiment: Experiment,
    *,
    message: str | None = None,
) -> None:
    if experiment.status != ExperimentStatus.DRAFT:
        raise PermissionDenied(
            message
            or (
                "La configuración metodológica solo puede modificarse "
                "mientras el experimento está en borrador."
            )
        )


@transaction.atomic
def create_experiment(
    *,
    researcher: User,
    name: str,
    description: str | None,
    closing_date: datetime | None,
    participant_limit: int | None,
    practice_attempts: int,
    official_attempts: int,
    min_wait_time_ms: int,
    max_wait_time_ms: int,
    minimum_valid_reaction_time_ms: int,
    maximum_valid_reaction_time_ms: int,
    show_average: bool = False,
    show_median: bool = False,
    show_minimum: bool = False,
    show_maximum: bool = False,
    show_valid_attempts: bool = False,
    show_invalid_attempts: bool = False,
) -> Experiment:
    """Validate, create, audit, and return a draft experiment."""

    if (
        researcher is None
        or researcher.pk is None
        or not researcher.is_active
        or researcher.role != UserRole.RESEARCHER
    ):
        raise ValidationError(
            {"researcher": "An active user with the researcher role is required."}
        )

    experiment = Experiment.objects.create(
        researcher=researcher,
        name=name,
        description=description,
        closing_date=closing_date,
        participant_limit=participant_limit,
        practice_attempts=practice_attempts,
        official_attempts=official_attempts,
        min_wait_time_ms=min_wait_time_ms,
        max_wait_time_ms=max_wait_time_ms,
        minimum_valid_reaction_time_ms=minimum_valid_reaction_time_ms,
        maximum_valid_reaction_time_ms=maximum_valid_reaction_time_ms,
        show_average=show_average,
        show_median=show_median,
        show_minimum=show_minimum,
        show_maximum=show_maximum,
        show_valid_attempts=show_valid_attempts,
        show_invalid_attempts=show_invalid_attempts,
    )
    record_audit_event(
        action=AuditAction.EXPERIMENT_CREATED,
        actor=researcher,
        experiment=experiment,
    )
    return experiment


@transaction.atomic
def update_experiment(
    *,
    experiment: Experiment,
    actor: User,
    name: str,
    description: str | None,
    closing_date: datetime | None,
    participant_limit: int | None,
    practice_attempts: int,
    official_attempts: int,
    min_wait_time_ms: int,
    max_wait_time_ms: int,
    minimum_valid_reaction_time_ms: int,
    maximum_valid_reaction_time_ms: int,
    show_average: bool | None = None,
    show_median: bool | None = None,
    show_minimum: bool | None = None,
    show_maximum: bool | None = None,
    show_valid_attempts: bool | None = None,
    show_invalid_attempts: bool | None = None,
) -> Experiment:
    """Update the full configuration of an owned draft experiment."""

    _validate_researcher_actor(actor, operation="update experiments")
    _validate_ownership(
        experiment,
        actor,
        operation="update",
    )
    locked_experiment = Experiment.objects.select_for_update().get(
        pk=experiment.pk
    )
    _validate_ownership(
        locked_experiment,
        actor,
        operation="update",
    )
    _require_draft_configuration(locked_experiment)

    editable_values = {
        "name": name,
        "description": description,
        "closing_date": closing_date,
        "participant_limit": participant_limit,
        "practice_attempts": practice_attempts,
        "official_attempts": official_attempts,
        "min_wait_time_ms": min_wait_time_ms,
        "max_wait_time_ms": max_wait_time_ms,
        "minimum_valid_reaction_time_ms": minimum_valid_reaction_time_ms,
        "maximum_valid_reaction_time_ms": maximum_valid_reaction_time_ms,
        "show_average": show_average,
        "show_median": show_median,
        "show_minimum": show_minimum,
        "show_maximum": show_maximum,
        "show_valid_attempts": show_valid_attempts,
        "show_invalid_attempts": show_invalid_attempts,
    }
    for field_name, value in editable_values.items():
        if value is not None:
            setattr(locked_experiment, field_name, value)

    locked_experiment.save()
    record_audit_event(
        action=AuditAction.EXPERIMENT_UPDATED,
        actor=actor,
        experiment=locked_experiment,
    )
    return locked_experiment


@transaction.atomic
def update_published_experiment_operations(
    *,
    experiment: Experiment,
    actor: User,
    closing_date: datetime | None,
    participant_limit: int | None,
    show_average: bool | None = None,
    show_median: bool | None = None,
    show_minimum: bool | None = None,
    show_maximum: bool | None = None,
    show_valid_attempts: bool | None = None,
    show_invalid_attempts: bool | None = None,
) -> Experiment:
    """Update safe operational and presentation values while active."""

    _validate_researcher_actor(actor, operation="update experiments")
    _validate_ownership(
        experiment,
        actor,
        operation="update",
    )
    locked_experiment = Experiment.objects.select_for_update().get(
        pk=experiment.pk
    )
    _validate_ownership(
        locked_experiment,
        actor,
        operation="update",
    )
    if locked_experiment.status != ExperimentStatus.ACTIVE:
        raise PermissionDenied(
            "Los experimentos finalizados no pueden modificarse."
        )

    if closing_date is not None and timezone.is_naive(closing_date):
        closing_date = timezone.make_aware(
            closing_date,
            timezone.get_current_timezone(),
        )

    errors = {}
    original_closing_date = locked_experiment.closing_date
    if original_closing_date is not None:
        if closing_date is None or closing_date < original_closing_date:
            errors["closing_date"] = (
                PUBLISHED_CLOSING_DATE_EXTENSION_ERROR
            )
    if (
        closing_date is not None
        and closing_date != original_closing_date
        and "closing_date" not in errors
        and closing_date <= timezone.now()
    ):
        errors["closing_date"] = CLOSING_DATE_FUTURE_ERROR

    original_participant_limit = locked_experiment.participant_limit
    if original_participant_limit is not None and (
        participant_limit is None
        or participant_limit < original_participant_limit
    ):
        errors["participant_limit"] = (
            PUBLISHED_PARTICIPANT_LIMIT_INCREASE_ERROR
        )

    participation_count = locked_experiment.participations.count()
    if (
        participant_limit is not None
        and "participant_limit" not in errors
        and participant_limit < participation_count
    ):
        errors["participant_limit"] = PARTICIPANT_LIMIT_BELOW_COUNT_ERROR

    if errors:
        raise ValidationError(errors)

    changed_fields = []
    for field_name, value in {
        "closing_date": closing_date,
        "participant_limit": participant_limit,
        "show_average": show_average,
        "show_median": show_median,
        "show_minimum": show_minimum,
        "show_maximum": show_maximum,
        "show_valid_attempts": show_valid_attempts,
        "show_invalid_attempts": show_invalid_attempts,
    }.items():
        if value is not None and getattr(locked_experiment, field_name) != value:
            setattr(locked_experiment, field_name, value)
            changed_fields.append(field_name)

    if changed_fields:
        locked_experiment.save()
        record_audit_event(
            action=AuditAction.EXPERIMENT_UPDATED,
            actor=actor,
            experiment=locked_experiment,
            metadata={"changed_fields": changed_fields},
        )
    return locked_experiment


def _locked_draft_experiment(
    *,
    experiment: Experiment,
    actor: User,
    operation: str,
    message: str | None = None,
) -> Experiment:
    _validate_researcher_actor(actor, operation=operation)
    _validate_ownership(
        experiment,
        actor,
        operation=operation,
    )
    locked_experiment = Experiment.objects.select_for_update().get(
        pk=experiment.pk
    )
    _validate_ownership(
        locked_experiment,
        actor,
        operation=operation,
    )
    _require_draft_configuration(locked_experiment, message=message)
    return locked_experiment


@transaction.atomic
def create_variable(
    *,
    experiment: Experiment,
    actor: User,
    name: str,
    description: str | None,
    variable_type: str,
    order: int,
) -> Variable:
    """Create a variable only while its experiment is a draft."""

    locked_experiment = _locked_draft_experiment(
        experiment=experiment,
        actor=actor,
        operation="configure",
        message=(
            "Las variables solo pueden modificarse mientras el experimento "
            "está en borrador."
        ),
    )
    variable = Variable(
        experiment=locked_experiment,
        name=name,
        description=description,
        type=variable_type,
        order=order,
    )
    variable.full_clean()
    variable.save()
    record_audit_event(
        action=AuditAction.EXPERIMENT_UPDATED,
        actor=actor,
        experiment=locked_experiment,
        metadata={
            "change_type": "VARIABLE_CREATED",
            "variable_id": variable.pk,
        },
    )
    return variable


@transaction.atomic
def update_variable(
    *,
    variable: Variable,
    actor: User,
    name: str,
    description: str | None,
    variable_type: str,
    order: int,
) -> Variable:
    """Update a variable only while its experiment is a draft."""

    locked_variable = (
        Variable.objects.select_for_update()
        .select_related("experiment")
        .get(pk=variable.pk)
    )
    _locked_draft_experiment(
        experiment=locked_variable.experiment,
        actor=actor,
        operation="configure",
        message=(
            "Las variables solo pueden modificarse mientras el experimento "
            "está en borrador."
        ),
    )
    choice_types = {
        VariableType.SINGLE_CHOICE,
        VariableType.MULTIPLE_CHOICE,
    }
    if (
        locked_variable.type in choice_types
        and variable_type not in choice_types
        and locked_variable.options.exists()
    ):
        raise ValidationError(
            {
                "type": (
                    "Eliminá primero las opciones configuradas antes de "
                    "cambiar el tipo de variable."
                )
            }
        )

    changed_fields = []
    for field_name, value in {
        "name": name,
        "description": description,
        "type": variable_type,
        "order": order,
    }.items():
        if getattr(locked_variable, field_name) != value:
            setattr(locked_variable, field_name, value)
            changed_fields.append(field_name)

    if not changed_fields:
        return locked_variable
    locked_variable.full_clean()
    locked_variable.save()
    record_audit_event(
        action=AuditAction.EXPERIMENT_UPDATED,
        actor=actor,
        experiment=locked_variable.experiment,
        metadata={
            "change_type": "VARIABLE_UPDATED",
            "variable_id": locked_variable.pk,
            "changed_fields": changed_fields,
        },
    )
    return locked_variable


@transaction.atomic
def delete_variable(
    *,
    variable: Variable,
    actor: User,
) -> None:
    """Delete a variable only while its experiment is a draft."""

    locked_variable = (
        Variable.objects.select_for_update()
        .select_related("experiment")
        .get(pk=variable.pk)
    )
    _locked_draft_experiment(
        experiment=locked_variable.experiment,
        actor=actor,
        operation="configure",
        message=(
            "Las variables solo pueden modificarse mientras el experimento "
            "está en borrador."
        ),
    )
    variable_id = locked_variable.pk
    experiment = locked_variable.experiment
    locked_variable.delete()
    record_audit_event(
        action=AuditAction.EXPERIMENT_UPDATED,
        actor=actor,
        experiment=experiment,
        metadata={
            "change_type": "VARIABLE_DELETED",
            "variable_id": variable_id,
        },
    )


@transaction.atomic
def create_variable_option(
    *,
    variable: Variable,
    actor: User,
    value: str,
    order: int,
) -> VariableOption:
    """Create an option only while its experiment is a draft."""

    locked_variable = (
        Variable.objects.select_for_update()
        .select_related("experiment")
        .get(pk=variable.pk)
    )
    _locked_draft_experiment(
        experiment=locked_variable.experiment,
        actor=actor,
        operation="configure",
        message=(
            "Las opciones no pueden modificarse después de publicar el "
            "experimento."
        ),
    )
    option = VariableOption(
        variable=locked_variable,
        value=value,
        order=order,
    )
    option.full_clean()
    option.save()
    record_audit_event(
        action=AuditAction.EXPERIMENT_UPDATED,
        actor=actor,
        experiment=locked_variable.experiment,
        metadata={
            "change_type": "VARIABLE_OPTION_CREATED",
            "variable_id": locked_variable.pk,
            "option_id": option.pk,
        },
    )
    return option


@transaction.atomic
def update_variable_option(
    *,
    option: VariableOption,
    actor: User,
    value: str,
    order: int,
) -> VariableOption:
    """Update an option only while its experiment is a draft."""

    locked_option = (
        VariableOption.objects.select_for_update()
        .select_related("variable__experiment")
        .get(pk=option.pk)
    )
    _locked_draft_experiment(
        experiment=locked_option.variable.experiment,
        actor=actor,
        operation="configure",
        message=(
            "Las opciones no pueden modificarse después de publicar el "
            "experimento."
        ),
    )
    changed_fields = []
    for field_name, field_value in {
        "value": value,
        "order": order,
    }.items():
        if getattr(locked_option, field_name) != field_value:
            setattr(locked_option, field_name, field_value)
            changed_fields.append(field_name)

    if not changed_fields:
        return locked_option
    locked_option.full_clean()
    locked_option.save()
    record_audit_event(
        action=AuditAction.EXPERIMENT_UPDATED,
        actor=actor,
        experiment=locked_option.variable.experiment,
        metadata={
            "change_type": "VARIABLE_OPTION_UPDATED",
            "variable_id": locked_option.variable_id,
            "option_id": locked_option.pk,
            "changed_fields": changed_fields,
        },
    )
    return locked_option


@transaction.atomic
def delete_variable_option(
    *,
    option: VariableOption,
    actor: User,
) -> None:
    """Delete an option only while its experiment is a draft."""

    locked_option = (
        VariableOption.objects.select_for_update()
        .select_related("variable__experiment")
        .get(pk=option.pk)
    )
    _locked_draft_experiment(
        experiment=locked_option.variable.experiment,
        actor=actor,
        operation="configure",
        message=(
            "Las opciones no pueden modificarse después de publicar el "
            "experimento."
        ),
    )
    option_id = locked_option.pk
    variable_id = locked_option.variable_id
    experiment = locked_option.variable.experiment
    locked_option.delete()
    record_audit_event(
        action=AuditAction.EXPERIMENT_UPDATED,
        actor=actor,
        experiment=experiment,
        metadata={
            "change_type": "VARIABLE_OPTION_DELETED",
            "variable_id": variable_id,
            "option_id": option_id,
        },
    )


@transaction.atomic
def publish_experiment(
    *,
    experiment: Experiment,
    actor: User,
) -> Experiment:
    """Publish one complete draft owned by an active researcher."""

    if (
        actor is None
        or actor.pk is None
        or not actor.is_active
        or actor.role != UserRole.RESEARCHER
    ):
        raise PermissionDenied(
            "Only active researchers can publish experiments."
        )
    if experiment.researcher_id != actor.pk:
        raise PermissionDenied(
            "Researchers can publish only their own experiments."
        )

    locked_experiment = (
        Experiment.objects.select_for_update()
        .prefetch_related("variables__options")
        .get(pk=experiment.pk)
    )
    if locked_experiment.researcher_id != actor.pk:
        raise PermissionDenied(
            "Researchers can publish only their own experiments."
        )
    if locked_experiment.status != ExperimentStatus.DRAFT:
        if locked_experiment.status == ExperimentStatus.ACTIVE:
            message = "El experimento ya fue publicado."
        else:
            message = (
                "Solo los experimentos en borrador pueden publicarse."
            )
        raise ValidationError(
            {"status": message}
        )

    errors = {}
    if not locked_experiment.name.strip():
        errors["name"] = (
            "El experimento necesita un nombre antes de publicarse."
        )
    if not (locked_experiment.description or "").strip():
        errors["description"] = (
            "El experimento necesita una descripción antes de publicarse."
        )
    if (
        locked_experiment.closing_date is not None
        and locked_experiment.closing_date <= timezone.now()
    ):
        errors["closing_date"] = CLOSING_DATE_FUTURE_ERROR

    variable_errors = []
    for variable in locked_experiment.variables.all():
        try:
            variable.full_clean()
        except ValidationError:
            variable_errors.append(
                f"La variable «{variable.name}» tiene una configuración "
                "inválida."
            )

        options = list(variable.options.all())
        if variable.type in {
            VariableType.SINGLE_CHOICE,
            VariableType.MULTIPLE_CHOICE,
        } and len(options) < 2:
            variable_errors.append(
                f"La variable «{variable.name}» necesita al menos dos "
                "opciones."
            )

        for option in options:
            try:
                option.full_clean()
            except ValidationError:
                variable_errors.append(
                    f"La opción «{option.value}» de la variable "
                    f"«{variable.name}» tiene una configuración inválida."
                )

    if variable_errors:
        errors["variables"] = variable_errors
    if errors:
        raise ValidationError(errors)

    previous_status = locked_experiment.status
    locked_experiment.status = ExperimentStatus.ACTIVE
    locked_experiment.activation_date = timezone.now()
    locked_experiment.full_clean()
    locked_experiment.save()

    record_audit_event(
        action=AuditAction.EXPERIMENT_STATUS_CHANGED,
        actor=actor,
        experiment=locked_experiment,
        metadata={
            "previous_status": previous_status,
            "new_status": ExperimentStatus.ACTIVE,
            "transition": "PUBLISHED",
        },
    )
    return locked_experiment


@transaction.atomic
def finish_experiment(
    *,
    experiment: Experiment,
    actor: User,
) -> Experiment:
    """Finish an owned active experiment and audit the transition."""

    _validate_researcher_actor(actor, operation="finish experiments")
    _validate_ownership(
        experiment,
        actor,
        operation="finish",
    )

    locked_experiment = Experiment.objects.select_for_update().get(
        pk=experiment.pk
    )
    _validate_ownership(
        locked_experiment,
        actor,
        operation="finish",
    )
    if locked_experiment.status != ExperimentStatus.ACTIVE:
        raise ValidationError(
            {"status": "El experimento ya no puede finalizarse."}
        )

    previous_status = locked_experiment.status
    locked_experiment.status = ExperimentStatus.FINISHED
    locked_experiment.completion_date = timezone.now()
    locked_experiment.save(update_fields=["status", "completion_date"])

    record_audit_event(
        action=AuditAction.EXPERIMENT_STATUS_CHANGED,
        actor=actor,
        experiment=locked_experiment,
        metadata={
            "previous_status": previous_status,
            "new_status": ExperimentStatus.FINISHED,
            "transition": "FINISHED",
        },
    )
    return locked_experiment


@transaction.atomic
def consolidate_experiment(*, experiment: Experiment, actor: User) -> Experiment:
    """Freeze the analytical set of an owned finished experiment."""

    _validate_researcher_actor(actor, operation="consolidate experiments")
    _validate_ownership(experiment, actor, operation="consolidate")
    locked_experiment = Experiment.objects.select_for_update().get(pk=experiment.pk)
    _validate_ownership(locked_experiment, actor, operation="consolidate")
    if locked_experiment.status != ExperimentStatus.FINISHED:
        raise ValidationError(
            {"status": "Solo los experimentos finalizados pueden consolidarse."}
        )
    if Participation.objects.filter(
        experiment=locked_experiment,
        status=ParticipationStatus.INCOMPLETE,
    ).exists():
        raise ValidationError(
            {
                "participations": (
                    "No se puede consolidar el experimento mientras existan "
                    "participaciones incompletas."
                )
            }
        )

    previous_status = locked_experiment.status
    locked_experiment.status = ExperimentStatus.CONSOLIDATED
    locked_experiment.consolidation_date = timezone.now()
    locked_experiment.save(update_fields=["status", "consolidation_date"])
    record_audit_event(
        action=AuditAction.EXPERIMENT_STATUS_CHANGED,
        actor=actor,
        experiment=locked_experiment,
        metadata={
            "from_status": previous_status,
            "to_status": ExperimentStatus.CONSOLIDATED,
        },
    )
    return locked_experiment


@transaction.atomic
def archive_experiment(*, experiment: Experiment, actor: User) -> Experiment:
    """Logically archive an owned consolidated experiment."""

    _validate_researcher_actor(actor, operation="archive experiments")
    _validate_ownership(experiment, actor, operation="archive")
    locked_experiment = Experiment.objects.select_for_update().get(pk=experiment.pk)
    _validate_ownership(locked_experiment, actor, operation="archive")
    if locked_experiment.status != ExperimentStatus.CONSOLIDATED:
        raise ValidationError(
            {"status": "Solo los experimentos consolidados pueden archivarse."}
        )

    previous_status = locked_experiment.status
    locked_experiment.status = ExperimentStatus.ARCHIVED
    locked_experiment.save(update_fields=["status"])
    record_audit_event(
        action=AuditAction.EXPERIMENT_STATUS_CHANGED,
        actor=actor,
        experiment=locked_experiment,
        metadata={
            "from_status": previous_status,
            "to_status": ExperimentStatus.ARCHIVED,
        },
    )
    return locked_experiment


@transaction.atomic
def unarchive_experiment(*, experiment: Experiment, actor: User) -> Experiment:
    """Return an owned archived experiment to consolidated visibility."""

    _validate_researcher_actor(actor, operation="unarchive experiments")
    _validate_ownership(experiment, actor, operation="unarchive")
    locked_experiment = Experiment.objects.select_for_update().get(
        pk=experiment.pk
    )
    _validate_ownership(locked_experiment, actor, operation="unarchive")
    if locked_experiment.status != ExperimentStatus.ARCHIVED:
        raise ValidationError(
            {"status": "Solo los experimentos archivados pueden desarchivarse."}
        )

    previous_status = locked_experiment.status
    locked_experiment.status = ExperimentStatus.CONSOLIDATED
    locked_experiment.save(update_fields=["status"])
    record_audit_event(
        action=AuditAction.EXPERIMENT_STATUS_CHANGED,
        actor=actor,
        experiment=locked_experiment,
        metadata={
            "from_status": previous_status,
            "to_status": ExperimentStatus.CONSOLIDATED,
        },
    )
    return locked_experiment
