"""Synthetic, reproducible data used exclusively for the TFI demonstration."""

from datetime import timedelta
from decimal import Decimal

from django.contrib.auth import get_user_model
from django.db import transaction
from django.db.models import Q
from django.utils import timezone

from analysis.services import (
    build_variable_relationship_analysis,
    calculate_analysis_result,
)
from audit.models import AuditEvent
from core.choices import (
    ExperimentStatus,
    ParticipationStatus,
    UserRole,
    VariableType,
)
from experiments.models import Experiment, Variable, VariableOption
from participations.models import (
    Participation,
    VariableResponse,
    VariableResponseOption,
)
from reaction_test.models import AttemptPhase, ReactionAttempt


DEMO_EMAIL = "demo.researcher@chronex.local"
DEMO_DEFAULT_PASSWORD = "DemoChronex123!"
DEMO_CORRELATIONS_NAME = "[DEMO] Correlaciones TFI"
DEMO_LIVE_NAME = "[DEMO] Flujo en vivo"
DEMO_EXPERIMENT_NAMES = (DEMO_CORRELATIONS_NAME, DEMO_LIVE_NAME)

AGES = tuple(range(18, 58, 2))
SLEEP_HOURS = (
    8.0,
    7.5,
    7.0,
    6.5,
    8.5,
    6.0,
    7.5,
    5.5,
    8.0,
    6.5,
    7.0,
    5.0,
    8.5,
    6.0,
    7.5,
    5.5,
    6.5,
    5.0,
    7.0,
    4.5,
)
REACTION_NOISE = (
    -26,
    -37,
    -5,
    -9,
    -12,
    -23,
    -27,
    29,
    -29,
    35,
    14,
    -36,
    -37,
    -29,
    -13,
    -11,
    24,
    37,
    -37,
    31,
)
OFFICIAL_TIME_OFFSETS = (-20, -10, 0, 10, 20)
MULTIPLE_CHOICE_PATTERNS = (
    ("Notebook",),
    ("Notebook", "Teléfono"),
    ("Teléfono",),
    ("Tablet", "Teléfono"),
    ("Notebook", "Tablet"),
)


def demo_experiments_queryset():
    """Return only experiments carrying both reserved demo identifiers."""

    return Experiment.objects.filter(
        researcher__email=DEMO_EMAIL,
        name__in=DEMO_EXPERIMENT_NAMES,
    )


def demo_exists():
    """Return whether at least one reserved demo experiment already exists."""

    return demo_experiments_queryset().exists()


def _create_researcher(password):
    user_model = get_user_model()
    researcher = user_model.objects.filter(email=DEMO_EMAIL).first()
    if researcher is None:
        return user_model.objects.create_user(
            email=DEMO_EMAIL,
            password=password,
            first_name="Demo",
            last_name="Researcher",
            role=UserRole.RESEARCHER,
        )
    if researcher.is_superuser:
        raise ValueError(
            "The reserved demo email belongs to a superuser and cannot be reused."
        )
    researcher.first_name = "Demo"
    researcher.last_name = "Researcher"
    researcher.role = UserRole.RESEARCHER
    researcher.is_active = True
    researcher.set_password(password)
    researcher.save()
    return researcher


def _create_variables(experiment):
    variables = {
        "age": Variable.objects.create(
            experiment=experiment,
            name="Edad",
            description="Edad expresada en años.",
            type=VariableType.NUMERIC,
            order=1,
        ),
        "sleep": Variable.objects.create(
            experiment=experiment,
            name="Horas de sueño",
            description="Horas dormidas la noche anterior.",
            type=VariableType.NUMERIC,
            order=2,
        ),
        "slept_well": Variable.objects.create(
            experiment=experiment,
            name="Durmió bien",
            description="Percepción general sobre el descanso.",
            type=VariableType.BOOLEAN,
            order=3,
        ),
        "sleep_quality": Variable.objects.create(
            experiment=experiment,
            name="Calidad del sueño",
            description="Valoración categórica del descanso.",
            type=VariableType.SINGLE_CHOICE,
            order=4,
        ),
        "devices": Variable.objects.create(
            experiment=experiment,
            name="Dispositivos utilizados",
            description="Dispositivos usados habitualmente.",
            type=VariableType.MULTIPLE_CHOICE,
            order=5,
        ),
    }
    quality_options = {
        value: VariableOption.objects.create(
            variable=variables["sleep_quality"],
            value=value,
            order=order,
        )
        for order, value in enumerate(("Mala", "Regular", "Buena"), start=1)
    }
    device_options = {
        value: VariableOption.objects.create(
            variable=variables["devices"],
            value=value,
            order=order,
        )
        for order, value in enumerate(
            ("Notebook", "Teléfono", "Tablet"),
            start=1,
        )
    }
    return variables, quality_options, device_options


def _create_variable_responses(
    participation,
    variables,
    quality_options,
    device_options,
    *,
    index,
    age,
    sleep_hours,
):
    VariableResponse.objects.create(
        participation=participation,
        variable=variables["age"],
        numeric_value=Decimal(age),
    )
    VariableResponse.objects.create(
        participation=participation,
        variable=variables["sleep"],
        numeric_value=Decimal(str(sleep_hours)),
    )
    slept_well = sleep_hours >= 7
    if index in {3, 14}:
        slept_well = not slept_well
    VariableResponse.objects.create(
        participation=participation,
        variable=variables["slept_well"],
        boolean_value=slept_well,
    )
    if sleep_hours >= 7.5:
        quality = "Buena"
    elif sleep_hours >= 6.0:
        quality = "Regular"
    else:
        quality = "Mala"
    VariableResponse.objects.create(
        participation=participation,
        variable=variables["sleep_quality"],
        variable_option=quality_options[quality],
    )
    devices_response = VariableResponse.objects.create(
        participation=participation,
        variable=variables["devices"],
    )
    pattern = MULTIPLE_CHOICE_PATTERNS[index % len(MULTIPLE_CHOICE_PATTERNS)]
    for device_name in pattern:
        VariableResponseOption.objects.create(
            response=devices_response,
            option=device_options[device_name],
        )


def _create_attempts(participation, *, index, mean_reaction_time_ms):
    base_time = participation.start_time + timedelta(minutes=1)
    for stimulus_number, reaction_time_ms in enumerate(
        (mean_reaction_time_ms - 15, mean_reaction_time_ms + 15),
        start=1,
    ):
        started_at = base_time + timedelta(seconds=stimulus_number)
        ReactionAttempt.objects.create(
            participation=participation,
            stimulus_number=stimulus_number,
            expected_response="LEFT",
            participant_response="LEFT",
            reaction_time_ms=reaction_time_ms,
            correct=True,
            started_at=started_at,
            responded_at=started_at + timedelta(milliseconds=reaction_time_ms),
            phase=AttemptPhase.PRACTICE,
            is_valid=True,
        )

    incorrect_attempts = {5} if index % 5 else {4, 5}
    for stimulus_number, offset in enumerate(OFFICIAL_TIME_OFFSETS, start=1):
        reaction_time_ms = mean_reaction_time_ms + offset
        expected_response = "LEFT" if stimulus_number % 2 else "RIGHT"
        is_correct = stimulus_number not in incorrect_attempts
        participant_response = (
            expected_response
            if is_correct
            else ("RIGHT" if expected_response == "LEFT" else "LEFT")
        )
        started_at = base_time + timedelta(minutes=1, seconds=stimulus_number)
        ReactionAttempt.objects.create(
            participation=participation,
            stimulus_number=stimulus_number,
            expected_response=expected_response,
            participant_response=participant_response,
            reaction_time_ms=reaction_time_ms,
            correct=is_correct,
            started_at=started_at,
            responded_at=started_at + timedelta(milliseconds=reaction_time_ms),
            phase=AttemptPhase.OFFICIAL,
            is_valid=True,
        )


def _mean_correlation(relationships, variable_name):
    variable_result = next(
        item for item in relationships if item["variable_name"] == variable_name
    )
    metric = next(
        item
        for item in variable_result["metrics"]
        if item["metric"] == "mean_reaction_time_ms"
    )
    return metric["coefficient"]


@transaction.atomic
def create_demo_data(*, password=DEMO_DEFAULT_PASSWORD):
    """Create both reproducible demo experiments and return their summary."""

    researcher = _create_researcher(password)
    now = timezone.now()
    correlations_experiment = Experiment.objects.create(
        researcher=researcher,
        name=DEMO_CORRELATIONS_NAME,
        description=(
            "Experimento de demostración con datos sintéticos para validar "
            "el análisis de relaciones entre variables del participante y "
            "resultados de tiempo de reacción."
        ),
        status=ExperimentStatus.FINISHED,
        activation_date=now - timedelta(days=3),
        completion_date=now - timedelta(days=1),
        practice_attempts=2,
        official_attempts=5,
        min_wait_time_ms=1000,
        max_wait_time_ms=3000,
        minimum_valid_reaction_time_ms=100,
        maximum_valid_reaction_time_ms=1500,
    )
    variables, quality_options, device_options = _create_variables(
        correlations_experiment
    )

    participation_start = now - timedelta(days=2)
    for index, (age, sleep_hours, noise) in enumerate(
        zip(AGES, SLEEP_HOURS, REACTION_NOISE)
    ):
        start_time = participation_start + timedelta(minutes=index * 10)
        participation = Participation.objects.create(
            experiment=correlations_experiment,
            start_time=start_time,
            end_time=start_time + timedelta(minutes=5),
            status=ParticipationStatus.COMPLETED,
            included=True,
        )
        _create_variable_responses(
            participation,
            variables,
            quality_options,
            device_options,
            index=index,
            age=age,
            sleep_hours=sleep_hours,
        )
        mean_reaction_time_ms = round(300 + 2 * age - 5 * sleep_hours + noise)
        _create_attempts(
            participation,
            index=index,
            mean_reaction_time_ms=mean_reaction_time_ms,
        )
        calculate_analysis_result(participation)

    live_experiment = Experiment.objects.create(
        researcher=researcher,
        name=DEMO_LIVE_NAME,
        description=(
            "Experimento preparado para completar una participación en vivo "
            "durante la demostración."
        ),
        status=ExperimentStatus.ACTIVE,
        activation_date=now,
        practice_attempts=2,
        official_attempts=5,
        min_wait_time_ms=1000,
        max_wait_time_ms=3000,
        minimum_valid_reaction_time_ms=100,
        maximum_valid_reaction_time_ms=1500,
    )
    Variable.objects.create(
        experiment=live_experiment,
        name="Edad",
        description="Edad expresada en años.",
        type=VariableType.NUMERIC,
        order=1,
    )
    Variable.objects.create(
        experiment=live_experiment,
        name="Durmió bien",
        description="Percepción general sobre el descanso.",
        type=VariableType.BOOLEAN,
        order=2,
    )

    relationships = build_variable_relationship_analysis(
        correlations_experiment
    )
    age_correlation = _mean_correlation(relationships, "Edad")
    sleep_correlation = _mean_correlation(relationships, "Horas de sueño")
    if age_correlation is None or age_correlation <= 0.5:
        raise ValueError("Demo age correlation must be greater than 0.5.")
    if sleep_correlation is None or sleep_correlation >= -0.4:
        raise ValueError("Demo sleep correlation must be less than -0.4.")

    return {
        "researcher": researcher,
        "correlations_experiment": correlations_experiment,
        "live_experiment": live_experiment,
        "participation_count": len(AGES),
        "age_correlation": age_correlation,
        "sleep_correlation": sleep_correlation,
    }


@transaction.atomic
def clear_demo_data():
    """Delete only records carrying the reserved demo identifiers."""

    user_model = get_user_model()
    researcher = user_model.objects.filter(email=DEMO_EMAIL).first()
    experiments = demo_experiments_queryset()
    experiment_ids = list(experiments.values_list("pk", flat=True))
    participation_ids = list(
        Participation.objects.filter(experiment_id__in=experiment_ids)
        .values_list("pk", flat=True)
    )
    counts = {
        "users": int(researcher is not None),
        "experiments": len(experiment_ids),
        "participations": len(participation_ids),
        "attempts": ReactionAttempt.objects.filter(
            participation_id__in=participation_ids
        ).count(),
        "responses": VariableResponse.objects.filter(
            participation_id__in=participation_ids
        ).count(),
        "audit_events": AuditEvent.objects.filter(
            Q(experiment_id__in=experiment_ids)
            | Q(participation_id__in=participation_ids)
        ).count(),
    }
    AuditEvent.objects.filter(
        Q(experiment_id__in=experiment_ids)
        | Q(participation_id__in=participation_ids)
    ).delete()
    VariableResponseOption.objects.filter(
        response__participation_id__in=participation_ids
    ).delete()
    VariableResponse.objects.filter(
        participation_id__in=participation_ids
    ).delete()
    experiments.delete()
    user_deleted = False
    if researcher is not None and not researcher.experiments.exists():
        researcher.delete()
        user_deleted = True
    counts["users_deleted"] = int(user_deleted)
    return counts
