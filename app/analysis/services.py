"""Services for calculating and reading statistical results."""

from collections import defaultdict
from statistics import StatisticsError, correlation, mean, median, stdev

from django.db import transaction
from django.db.models import Case, Count, F, FloatField, Prefetch, Q, Value, When
from django.db.models.functions import Cast, Coalesce

from core.choices import ParticipationStatus, VariableType
from core.constants import MIN_ANALYSIS_SAMPLE_SIZE
from experiments.models import VariableOption
from participations.models import VariableResponse
from reaction_test.models import AttemptPhase
from reaction_test.models import ReactionAttempt

from .models import AnalysisResult


def _reaction_time_statistics(reaction_times):
    """Return the statistical fields shared by individual and group summaries."""

    if not reaction_times:
        return {
            "mean_reaction_time_ms": None,
            "median_reaction_time_ms": None,
            "standard_deviation_ms": None,
            "minimum_reaction_time_ms": None,
            "maximum_reaction_time_ms": None,
        }

    return {
        "mean_reaction_time_ms": mean(reaction_times),
        "median_reaction_time_ms": median(reaction_times),
        "standard_deviation_ms": (
            stdev(reaction_times) if len(reaction_times) > 1 else 0
        ),
        "minimum_reaction_time_ms": min(reaction_times),
        "maximum_reaction_time_ms": max(reaction_times),
    }


@transaction.atomic
def calculate_analysis_result(participation):
    """Calculate and persist the individual result for ``participation``.

    Only valid official attempts contribute to correctness counts and reaction
    time statistics. Practice attempts are intentionally ignored.
    """

    official_attempts = participation.reaction_attempts.filter(
        phase=AttemptPhase.OFFICIAL
    )
    total_attempts = official_attempts.count()

    valid_attempts_queryset = official_attempts.filter(is_valid=True)
    valid_attempts = valid_attempts_queryset.count()
    correct_attempts = valid_attempts_queryset.filter(correct=True).count()
    incorrect_attempts = valid_attempts - correct_attempts

    reaction_times = list(
        valid_attempts_queryset.values_list("reaction_time_ms", flat=True)
    )

    statistics = _reaction_time_statistics(reaction_times)

    analysis_result, _ = AnalysisResult.objects.update_or_create(
        participation=participation,
        defaults={
            "total_attempts": total_attempts,
            "valid_attempts": valid_attempts,
            "correct_attempts": correct_attempts,
            "incorrect_attempts": incorrect_attempts,
            **statistics,
        },
    )
    return analysis_result


def get_experiment_participation_rows(experiment):
    """Return the ordered, presentation-ready participation row queryset."""

    accuracy_expression = (
        Cast(F("analysis_result__correct_attempts"), FloatField())
        * Value(100.0)
        / Cast(F("analysis_result__valid_attempts"), FloatField())
    )
    return (
        experiment.participations.select_related("analysis_result")
        .annotate(
            result_valid_attempts=Coalesce(
                "analysis_result__valid_attempts",
                Value(0),
            ),
            result_accuracy_percentage=Case(
                When(
                    analysis_result__valid_attempts__gt=0,
                    then=accuracy_expression,
                ),
                default=Value(None),
                output_field=FloatField(),
            ),
            result_mean_reaction_time_ms=F(
                "analysis_result__mean_reaction_time_ms"
            ),
        )
        .order_by("-start_time", "-pk")
    )


def build_experiment_results(experiment, *, include_participation_rows=True):
    """Build the read-only results context for one experiment.

    Experiment-level metrics contain only valid official attempts from
    completed participations explicitly included in the analysis. Individual
    rows reuse the persisted :class:`AnalysisResult` generated when each
    participation was completed.
    """

    if include_participation_rows:
        participations = list(get_experiment_participation_rows(experiment))
        total_participations = len(participations)
        completed_participations = sum(
            participation.status == ParticipationStatus.COMPLETED
            for participation in participations
        )
        included_participations = sum(
            participation.status == ParticipationStatus.COMPLETED
            and participation.included
            for participation in participations
        )
    else:
        participation_counts = experiment.participations.aggregate(
            total=Count("pk"),
            completed=Count(
                "pk",
                filter=Q(status=ParticipationStatus.COMPLETED),
            ),
            included=Count(
                "pk",
                filter=Q(
                    status=ParticipationStatus.COMPLETED,
                    included=True,
                ),
            ),
        )
        total_participations = participation_counts["total"]
        completed_participations = participation_counts["completed"]
        included_participations = participation_counts["included"]
        participations = ()

    valid_official_attempts = list(
        ReactionAttempt.objects.filter(
            participation__experiment=experiment,
            participation__status=ParticipationStatus.COMPLETED,
            participation__included=True,
            phase=AttemptPhase.OFFICIAL,
            is_valid=True,
        ).values_list("correct", "reaction_time_ms")
    )
    reaction_times = [
        reaction_time_ms
        for _, reaction_time_ms in valid_official_attempts
    ]
    correct_attempts = sum(
        1 for correct, _ in valid_official_attempts if correct
    )
    valid_attempts = len(valid_official_attempts)

    participation_rows = []
    for participation in participations:
        participation_rows.append(
            {
                "participation": participation,
                "valid_attempts": participation.result_valid_attempts,
                "accuracy_percentage": (
                    participation.result_accuracy_percentage
                ),
                "mean_reaction_time_ms": (
                    participation.result_mean_reaction_time_ms
                ),
            }
        )

    return {
        "summary": {
            "total_participations": total_participations,
            "completed_participations": completed_participations,
            "included_participations": included_participations,
            "excluded_participations": (
                completed_participations - included_participations
            ),
        },
        "metrics": {
            "valid_attempts": valid_attempts,
            "correct_attempts": correct_attempts,
            "incorrect_attempts": valid_attempts - correct_attempts,
            "accuracy_percentage": (
                correct_attempts / valid_attempts * 100
                if valid_attempts
                else None
            ),
            **_reaction_time_statistics(reaction_times),
        },
        "participation_rows": participation_rows,
    }


CORRELATION_METHOD = "PEARSON"
CORRELATION_METRICS = (
    (
        "mean_reaction_time_ms",
        "Tiempo medio de reacci\u00f3n",
    ),
    (
        "median_reaction_time_ms",
        "Mediana del tiempo de reacci\u00f3n",
    ),
    ("accuracy", "Precisi\u00f3n"),
)


def _individual_metrics(result):
    """Return the participation-level metrics used in relationship analysis."""

    if result is None or result.valid_attempts == 0:
        return None
    return {
        "mean_reaction_time_ms": result.mean_reaction_time_ms,
        "median_reaction_time_ms": result.median_reaction_time_ms,
        "accuracy": result.correct_attempts / result.valid_attempts,
        "valid_attempts": result.valid_attempts,
        "correct_attempts": result.correct_attempts,
    }


def _correlation_strength(coefficient):
    magnitude = abs(coefficient)
    if magnitude < 0.20:
        return "muy d\u00e9bil"
    if magnitude < 0.40:
        return "d\u00e9bil"
    if magnitude < 0.60:
        return "moderada"
    if magnitude < 0.80:
        return "fuerte"
    return "muy fuerte"


def _correlation_direction(coefficient):
    if coefficient > 0:
        return "positiva"
    if coefficient < 0:
        return "negativa"
    return "sin relaci\u00f3n lineal apreciable"


def _numeric_relationship(metric_key, metric_label, pairs):
    """Build one safe Pearson result from participation-level pairs."""

    sample_size = len(pairs)
    result = {
        "metric": metric_key,
        "label": metric_label,
        "method": CORRELATION_METHOD,
        "sample_size": sample_size,
        "coefficient": None,
        "strength": None,
        "direction": None,
        "interpretation": (
            "Datos insuficientes para calcular la relaci\u00f3n."
        ),
        "status": "INSUFFICIENT_DATA",
    }
    if sample_size < MIN_ANALYSIS_SAMPLE_SIZE:
        return result

    x_values = [pair[0] for pair in pairs]
    y_values = [pair[1] for pair in pairs]
    if len(set(x_values)) < 2 or len(set(y_values)) < 2:
        result.update(
            {
                "status": "NO_VARIABILITY",
                "interpretation": (
                    "No existe variabilidad suficiente para calcular la "
                    "relaci\u00f3n."
                ),
            }
        )
        return result

    try:
        coefficient = correlation(x_values, y_values)
    except StatisticsError:
        return result

    if abs(coefficient) < 1e-12:
        coefficient = 0.0
    strength = _correlation_strength(coefficient)
    direction = _correlation_direction(coefficient)
    if coefficient == 0:
        interpretation = "Sin relaci\u00f3n lineal apreciable."
    else:
        interpretation = f"Relaci\u00f3n {direction} {strength}."
    result.update(
        {
            "status": "GENERATED",
            "coefficient": coefficient,
            "strength": strength,
            "direction": direction,
            "interpretation": interpretation,
        }
    )
    return result


def analyze_numeric_variable(variable, responses, metrics_by_participation):
    """Correlate one numeric response with individual outcome metrics."""

    numeric_values = {
        response.participation_id: float(response.numeric_value)
        for response in responses
        if response.numeric_value is not None
        and response.participation_id in metrics_by_participation
    }
    metric_results = []
    for metric_key, metric_label in CORRELATION_METRICS:
        pairs = [
            (value, metrics_by_participation[participation_id][metric_key])
            for participation_id, value in numeric_values.items()
            if metrics_by_participation[participation_id][metric_key] is not None
        ]
        metric_results.append(
            _numeric_relationship(metric_key, metric_label, pairs)
        )
    return {
        "variable_id": variable.pk,
        "variable_name": variable.name,
        "variable_description": variable.description or "",
        "type": VariableType.NUMERIC,
        "type_label": variable.get_type_display(),
        "sample_size": len(numeric_values),
        "metrics": metric_results,
    }


def _group_summary(label, order, participation_ids, metrics_by_participation):
    group_metrics = [
        metrics_by_participation[participation_id]
        for participation_id in participation_ids
        if participation_id in metrics_by_participation
    ]
    if not group_metrics:
        return {
            "label": label,
            "order": order,
            "sample_size": 0,
            "mean_reaction_time_ms": None,
            "median_reaction_time_ms": None,
            "accuracy": None,
            "accuracy_percentage": None,
        }
    accuracy = mean(item["accuracy"] for item in group_metrics)
    return {
        "label": label,
        "order": order,
        "sample_size": len(group_metrics),
        "mean_reaction_time_ms": mean(
            item["mean_reaction_time_ms"] for item in group_metrics
        ),
        "median_reaction_time_ms": median(
            item["median_reaction_time_ms"] for item in group_metrics
        ),
        "accuracy": accuracy,
        "accuracy_percentage": accuracy * 100,
    }


def analyze_boolean_variable(variable, responses, metrics_by_participation):
    """Summarize participant metrics for the Yes and No groups."""

    grouped_ids = {True: [], False: []}
    for response in responses:
        if (
            response.boolean_value is not None
            and response.participation_id in metrics_by_participation
        ):
            grouped_ids[response.boolean_value].append(response.participation_id)
    groups = [
        _group_summary("S\u00ed", 1, grouped_ids[True], metrics_by_participation),
        _group_summary("No", 2, grouped_ids[False], metrics_by_participation),
    ]
    populated = [group for group in groups if group["sample_size"]]
    conclusion = None
    if len(populated) == 2:
        fastest = min(populated, key=lambda group: group["mean_reaction_time_ms"])
        if populated[0]["mean_reaction_time_ms"] != populated[1]["mean_reaction_time_ms"]:
            conclusion = (
                f'El grupo que respondi\u00f3 "{fastest["label"]}" present\u00f3 '
                "un tiempo medio menor."
            )
    return _categorical_result(variable, groups, conclusion=conclusion)


def analyze_single_choice_variable(variable, responses, metrics_by_participation):
    """Summarize mutually exclusive groups in configured option order."""

    grouped_ids = defaultdict(list)
    for response in responses:
        if (
            response.variable_option_id is not None
            and response.participation_id in metrics_by_participation
        ):
            grouped_ids[response.variable_option_id].append(
                response.participation_id
            )
    groups = [
        _group_summary(
            option.value,
            option.order,
            grouped_ids[option.pk],
            metrics_by_participation,
        )
        for option in variable.analysis_options
    ]
    return _categorical_result(variable, groups)


def analyze_multiple_choice_variable(variable, responses, metrics_by_participation):
    """Summarize each non-exclusive selected option independently."""

    grouped_ids = defaultdict(set)
    for response in responses:
        if response.participation_id not in metrics_by_participation:
            continue
        for option in response.analysis_selected_options:
            grouped_ids[option.pk].add(response.participation_id)
    groups = [
        _group_summary(
            option.value,
            option.order,
            grouped_ids[option.pk],
            metrics_by_participation,
        )
        for option in variable.analysis_options
    ]
    return _categorical_result(
        variable,
        groups,
        non_exclusive=True,
    )


def _categorical_result(variable, groups, *, conclusion=None, non_exclusive=False):
    return {
        "variable_id": variable.pk,
        "variable_name": variable.name,
        "variable_description": variable.description or "",
        "type": variable.type,
        "type_label": variable.get_type_display(),
        "sample_size": None,
        "groups": groups,
        "conclusion": conclusion,
        "non_exclusive": non_exclusive,
    }


def build_variable_relationship_analysis(experiment):
    """Build current per-variable analysis for an experiment.

    Only completed, included participations with an individual result based on
    at least one valid official attempt are eligible. The result is calculated
    on demand, so review changes in active and finished experiments are never
    stale and no analytical snapshot is mutated.
    """

    analysis_results = AnalysisResult.objects.filter(
        participation__experiment=experiment,
        participation__status=ParticipationStatus.COMPLETED,
        participation__included=True,
        valid_attempts__gt=0,
    ).select_related("participation")
    metrics_by_participation = {
        result.participation_id: _individual_metrics(result)
        for result in analysis_results
    }
    eligible_ids = set(metrics_by_participation)

    response_queryset = (
        VariableResponse.objects.filter(participation_id__in=eligible_ids)
        .select_related("variable_option")
        .prefetch_related(
            Prefetch(
                "selected_options",
                queryset=VariableOption.objects.order_by("order", "pk"),
                to_attr="analysis_selected_options",
            )
        )
        .order_by("variable_id", "participation_id")
    )
    variables = list(
        experiment.variables.prefetch_related(
            Prefetch(
                "options",
                queryset=VariableOption.objects.order_by("order", "pk"),
                to_attr="analysis_options",
            ),
            Prefetch(
                "responses",
                queryset=response_queryset,
                to_attr="analysis_responses",
            ),
        ).order_by("order", "pk")
    )

    analyzers = {
        VariableType.NUMERIC: analyze_numeric_variable,
        VariableType.BOOLEAN: analyze_boolean_variable,
        VariableType.SINGLE_CHOICE: analyze_single_choice_variable,
        VariableType.MULTIPLE_CHOICE: analyze_multiple_choice_variable,
    }
    results = []
    for variable in variables:
        result = analyzers[variable.type](
            variable,
            variable.analysis_responses,
            metrics_by_participation,
        )
        if result["type"] != VariableType.NUMERIC:
            answered_ids = {
                response.participation_id
                for response in variable.analysis_responses
                if response.participation_id in eligible_ids
            }
            result["sample_size"] = len(answered_ids)
        results.append(result)
    return results
