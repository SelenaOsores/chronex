"""Services that coordinate the participation lifecycle."""

from django.core.exceptions import PermissionDenied, ValidationError
from django.db import transaction
from django.utils import timezone

from analysis.services import calculate_analysis_result
from audit.models import AuditAction
from audit.services import record_audit_event
from core.choices import (
    ExperimentStatus,
    ParticipationStatus,
    UserRole,
    VariableType,
)
from experiments.models import Experiment

from .models import Participation, VariableResponse, VariableResponseOption


EXPERIMENT_UNAVAILABLE_MESSAGES = {
    "NOT_ACTIVE": "Este experimento no está activo actualmente.",
    "NOT_STARTED": "Este experimento todavía no comenzó.",
    "CLOSED": "Este experimento ya no acepta nuevas participaciones.",
    "PARTICIPANT_LIMIT_REACHED": (
        "Este experimento alcanzó el límite de participantes."
    ),
}


class ExperimentUnavailableError(ValidationError):
    """Identify why a new public participation cannot be started."""

    def __init__(self, reason):
        self.reason = reason
        super().__init__(EXPERIMENT_UNAVAILABLE_MESSAGES[reason])


MANUAL_EXCLUSION_REASON = "Excluida manualmente por el investigador."
REVIEWABLE_EXPERIMENT_STATUSES = {
    ExperimentStatus.ACTIVE,
    ExperimentStatus.FINISHED,
}


def get_experiment_unavailability_reason(experiment, *, at=None):
    """Return why an experiment cannot accept a public participation."""

    at = at or timezone.now()

    if experiment.status != ExperimentStatus.ACTIVE:
        return "NOT_ACTIVE"
    if experiment.activation_date and at < experiment.activation_date:
        return "NOT_STARTED"
    if experiment.closing_date and at >= experiment.closing_date:
        return "CLOSED"
    if experiment.participant_limit is not None:
        participation_count = experiment.participations.count()
        if participation_count >= experiment.participant_limit:
            return "PARTICIPANT_LIMIT_REACHED"

    return None


@transaction.atomic
def save_variable_responses(participation, cleaned_data):
    """Replace and return every variable response for a participation."""
    if participation.status != ParticipationStatus.INCOMPLETE:
        raise ValidationError(
            "Variable responses can only be saved for incomplete participations."
        )

    variables = list(
        participation.experiment.variables.prefetch_related("options").all()
    )
    participation.variable_responses.all().delete()

    responses = []
    for variable in variables:
        value = cleaned_data[f"variable_{variable.pk}"]
        response_values = {
            "participation": participation,
            "variable": variable,
        }

        if variable.type == VariableType.NUMERIC:
            response_values["numeric_value"] = value
        elif variable.type == VariableType.BOOLEAN:
            response_values["boolean_value"] = value
        elif variable.type == VariableType.SINGLE_CHOICE:
            response_values["variable_option"] = value
        else:
            selected_options = list(value)
            selected_option_ids = [option.pk for option in selected_options]
            if not selected_options:
                raise ValidationError(
                    {f"variable_{variable.pk}": "Seleccioná al menos una opción."}
                )
            if None in selected_option_ids or len(selected_option_ids) != len(
                set(selected_option_ids)
            ):
                raise ValidationError(
                    {f"variable_{variable.pk}": "Las opciones no pueden repetirse."}
                )
            valid_options = list(
                variable.options.filter(pk__in=selected_option_ids).order_by(
                    "order", "pk"
                )
            )
            if len(valid_options) != len(selected_option_ids):
                raise ValidationError(
                    {
                        f"variable_{variable.pk}": (
                            "Todas las opciones deben pertenecer a la variable."
                        )
                    }
                )
            response = VariableResponse.objects.create(**response_values)
            for option in valid_options:
                VariableResponseOption.objects.create(
                    response=response,
                    option=option,
                )

        if variable.type != VariableType.MULTIPLE_CHOICE:
            response = VariableResponse.objects.create(**response_values)
        responses.append(response)

    return responses


@transaction.atomic
def start_participation(experiment, browser_token=None, *, request=None):
    """Create one incomplete participation when the experiment is available."""

    locked_experiment = Experiment.objects.select_for_update().get(
        pk=experiment.pk
    )
    unavailable_reason = get_experiment_unavailability_reason(
        locked_experiment
    )
    if unavailable_reason is not None:
        raise ExperimentUnavailableError(unavailable_reason)

    creation_values = {
        "experiment": locked_experiment,
        "status": ParticipationStatus.INCOMPLETE,
        "included": False,
        "end_time": None,
    }

    if browser_token is not None:
        creation_values["browser_token"] = browser_token

    participation = Participation.objects.create(**creation_values)
    record_audit_event(
        action=AuditAction.PARTICIPATION_STARTED,
        request=request,
        experiment=locked_experiment,
        participation=participation,
        use_request_user=False,
    )
    return participation


@transaction.atomic
def finish_participation(
    participation,
    *,
    included=True,
    exclusion_reason=None,
    request=None,
):
    """Complete a participation and calculate its individual result."""

    Participation.objects.select_for_update().get(pk=participation.pk)
    participation.refresh_from_db()
    if participation.status == ParticipationStatus.COMPLETED:
        return participation
    if participation.status != ParticipationStatus.INCOMPLETE:
        raise ValidationError(
            "Only incomplete participations can be completed."
        )

    participation.status = ParticipationStatus.COMPLETED
    participation.end_time = timezone.now()
    participation.included = included
    participation.exclusion_reason = exclusion_reason

    participation.save()
    calculate_analysis_result(participation)
    record_audit_event(
        action=AuditAction.PARTICIPATION_COMPLETED,
        request=request,
        experiment=participation.experiment,
        participation=participation,
        use_request_user=False,
    )

    return participation


def _validate_analysis_review_actor(actor, experiment):
    """Require an active researcher who owns the experiment."""

    if (
        actor is None
        or actor.pk is None
        or not actor.is_active
        or actor.role != UserRole.RESEARCHER
    ):
        raise PermissionDenied(
            "Only active researchers can review participation inclusion."
        )
    if experiment.researcher_id != actor.pk:
        raise PermissionDenied(
            "Researchers can review only their own experiment data."
        )


@transaction.atomic
def set_participation_analysis_inclusion(
    *,
    experiment,
    participation,
    actor,
    included,
):
    """Include or exclude one completed participation from aggregate results.

    Responses, attempts, and the individual ``AnalysisResult`` remain intact.
    The exclusion reason is maintained solely to satisfy the current
    ``Participation`` integrity rules.
    """

    _validate_analysis_review_actor(actor, experiment)
    locked_experiment = Experiment.objects.select_for_update().get(
        pk=experiment.pk
    )
    _validate_analysis_review_actor(actor, locked_experiment)

    if locked_experiment.status not in REVIEWABLE_EXPERIMENT_STATUSES:
        raise ValidationError(
            "Participation inclusion can be reviewed only for active or "
            "finished experiments."
        )

    locked_participation = (
        Participation.objects.select_for_update()
        .select_related("experiment")
        .get(pk=participation.pk)
    )
    if locked_participation.experiment_id != locked_experiment.pk:
        raise ValidationError(
            "The participation does not belong to the selected experiment."
        )
    if locked_participation.status != ParticipationStatus.COMPLETED:
        raise ValidationError(
            "Only completed participations can be reviewed for analysis."
        )
    if locked_participation.included is included:
        return locked_participation

    previous_included = locked_participation.included
    locked_participation.included = included
    locked_participation.exclusion_reason = (
        None if included else MANUAL_EXCLUSION_REASON
    )
    locked_participation.save(
        update_fields=["included", "exclusion_reason"]
    )

    record_audit_event(
        action=AuditAction.EXPERIMENT_UPDATED,
        actor=actor,
        experiment=locked_experiment,
        participation=locked_participation,
        metadata={
            "change_type": (
                "PARTICIPATION_REINCLUDED"
                if included
                else "PARTICIPATION_EXCLUDED"
            ),
            "previous_included": previous_included,
            "new_included": included,
        },
    )
    return locked_participation


def exclude_participation_from_analysis(*, experiment, participation, actor):
    """Exclude a completed participation without deleting its data."""

    return set_participation_analysis_inclusion(
        experiment=experiment,
        participation=participation,
        actor=actor,
        included=False,
    )


def include_participation_in_analysis(*, experiment, participation, actor):
    """Reinclude a completed participation in aggregate analysis."""

    return set_participation_analysis_inclusion(
        experiment=experiment,
        participation=participation,
        actor=actor,
        included=True,
    )
