"""CSV construction services for Chronex experiment exports."""

import csv
import io

from django.db.models import Prefetch
from django.utils.text import slugify
from django.utils import timezone

from analysis.models import AnalysisResult
from analysis.services import (
    build_experiment_results,
    build_variable_relationship_analysis,
)
from core.choices import ParticipationStatus
from experiments.models import VariableOption
from participations.models import Participation, VariableResponse
from reaction_test.models import AttemptPhase, ReactionAttempt


UTF8_BOM = "\ufeff"

PARTICIPATION_HEADERS = [
    "Participaci\u00f3n",
    "Inicio",
    "Finalizaci\u00f3n",
    "Estado",
    "Intentos oficiales",
    "Intentos v\u00e1lidos",
    "Respuestas correctas",
    "Tiempo medio de reacci\u00f3n (ms)",
    "Mediana del tiempo de reacci\u00f3n (ms)",
]

OFFICIAL_ATTEMPT_HEADERS = [
    "Intento",
    "Participaci\u00f3n",
    "N\u00famero de est\u00edmulo",
    "Respuesta esperada",
    "Respuesta recibida",
    "Tiempo de reacci\u00f3n (ms)",
    "Respuesta correcta",
    "Intento v\u00e1lido",
    "Fecha y hora",
]


def participations_export_filename(experiment) -> str:
    """Return the stable filename for a participation summary export."""

    return f"experiment_{experiment.pk}_participations.csv"


def official_attempts_export_filename(experiment) -> str:
    """Return the stable filename for an official-attempt export."""

    return f"experiment_{experiment.pk}_official_attempts.csv"


def analysis_results_export_filename(experiment) -> str:
    """Return a readable stable filename for the analytical report."""

    readable_name = slugify(experiment.name) or f"experimento-{experiment.pk}"
    return f"chronex_{readable_name}_resultados.csv"


def build_participations_csv(experiment) -> str:
    """Build a CSV containing completed participations and stored analyses."""

    variables = list(experiment.variables.order_by("order", "pk"))
    variable_columns = _build_variable_columns(variables)

    response_queryset = VariableResponse.objects.select_related(
        "variable_option"
    ).prefetch_related(
        Prefetch(
            "selected_options",
            queryset=VariableOption.objects.order_by("order", "pk"),
            to_attr="export_selected_options",
        )
    ).order_by("variable_id", "pk")
    participations = (
        Participation.objects.filter(
            experiment=experiment,
            status=ParticipationStatus.COMPLETED,
        )
        .select_related("analysis_result")
        .prefetch_related(
            Prefetch(
                "variable_responses",
                queryset=response_queryset,
                to_attr="export_variable_responses",
            )
        )
        .order_by("pk")
    )

    output = io.StringIO(newline="")
    output.write(UTF8_BOM)
    writer = csv.writer(output, delimiter=";")
    writer.writerow(PARTICIPATION_HEADERS + list(variable_columns.values()))

    for participation in participations:
        analysis_result = _get_analysis_result(participation)
        responses = {
            response.variable_id: response
            for response in participation.export_variable_responses
        }
        statistics = _analysis_values(analysis_result)
        variable_values = [
            _response_value(responses.get(variable.pk)) for variable in variables
        ]
        writer.writerow(
            [
                participation.pk,
                _local_datetime(participation.start_time),
                _local_datetime(participation.end_time),
                participation.get_status_display(),
                *statistics,
                *variable_values,
            ]
        )

    return output.getvalue()


def build_official_attempts_csv(experiment) -> str:
    """Build a CSV containing only official attempts for one experiment."""

    attempts = (
        ReactionAttempt.objects.filter(
            participation__experiment=experiment,
            phase=AttemptPhase.OFFICIAL,
        )
        .select_related("participation")
        .order_by("participation_id", "stimulus_number", "pk")
    )

    output = io.StringIO(newline="")
    output.write(UTF8_BOM)
    writer = csv.writer(output, delimiter=";")
    writer.writerow(OFFICIAL_ATTEMPT_HEADERS)

    for attempt in attempts:
        writer.writerow(
            [
                attempt.pk,
                attempt.participation_id,
                attempt.stimulus_number,
                _response_label(attempt.expected_response),
                _response_label(attempt.participant_response),
                attempt.reaction_time_ms,
                _yes_no(attempt.correct),
                _yes_no(attempt.is_valid),
                _local_datetime(attempt.responded_at),
            ]
        )

    return output.getvalue()


def build_analysis_results_csv(experiment) -> str:
    """Build a human-readable CSV report with general and variable results."""

    experiment_results = build_experiment_results(experiment)
    relationships = build_variable_relationship_analysis(experiment)
    summary = experiment_results["summary"]
    metrics = experiment_results["metrics"]

    output = io.StringIO(newline="")
    output.write(UTF8_BOM)
    writer = csv.writer(output, delimiter=";")
    writer.writerow(["RESULTADOS GENERALES"])
    writer.writerow(["Experimento", experiment.name])
    writer.writerow(["Estado", experiment.get_status_display()])
    writer.writerow(
        ["Participaciones registradas", summary["total_participations"]]
    )
    writer.writerow(
        ["Participaciones incluidas", summary["included_participations"]]
    )
    writer.writerow(
        ["Precisi\u00f3n", _format_percentage(metrics["accuracy_percentage"])]
    )
    writer.writerow(
        [
            "Tiempo medio de reacci\u00f3n",
            _format_milliseconds(metrics["mean_reaction_time_ms"]),
        ]
    )
    writer.writerow(
        ["Mediana", _format_milliseconds(metrics["median_reaction_time_ms"])]
    )
    writer.writerow([])
    writer.writerow(["RELACI\u00d3N ENTRE VARIABLES Y RESULTADOS"])

    numeric_results = [
        item for item in relationships if item["type"] == "NUMERIC"
    ]
    if numeric_results:
        writer.writerow(
            [
                "Variable",
                "Tipo",
                "Resultado analizado",
                "M\u00e9todo",
                "Coeficiente",
                "Interpretaci\u00f3n",
                "n",
            ]
        )
        for relationship in numeric_results:
            for metric in relationship["metrics"]:
                writer.writerow(
                    [
                        relationship["variable_name"],
                        relationship["type_label"],
                        metric["label"],
                        "Pearson",
                        _format_number(metric["coefficient"], digits=3),
                        _csv_correlation_interpretation(metric),
                        metric["sample_size"],
                    ]
                )

    categorical_results = [
        item for item in relationships if item["type"] != "NUMERIC"
    ]
    if categorical_results:
        if numeric_results:
            writer.writerow([])
        writer.writerow(
            [
                "Variable",
                "Tipo",
                "Categor\u00eda",
                "n",
                "Tiempo medio (ms)",
                "Mediana (ms)",
                "Precisi\u00f3n",
            ]
        )
        for relationship in categorical_results:
            for group in relationship["groups"]:
                writer.writerow(
                    [
                        relationship["variable_name"],
                        relationship["type_label"],
                        group["label"],
                        group["sample_size"],
                        _format_number(group["mean_reaction_time_ms"]),
                        _format_number(group["median_reaction_time_ms"]),
                        _format_percentage(group["accuracy_percentage"]),
                    ]
                )
            if relationship["non_exclusive"]:
                writer.writerow(
                    [
                        relationship["variable_name"],
                        "Aclaraci\u00f3n",
                        (
                            "Las categor\u00edas no son excluyentes; una misma "
                            "participaci\u00f3n puede aparecer en m\u00e1s de una opci\u00f3n."
                        ),
                    ]
                )
    if not relationships:
        writer.writerow(["Sin variables configuradas para analizar."])

    return output.getvalue()


def _build_variable_columns(variables) -> dict[int, str]:
    """Map variable IDs to their researcher-facing labels."""

    return {variable.pk: variable.name for variable in variables}


def _get_analysis_result(participation):
    """Return a prefetched analysis result or ``None`` when absent."""

    try:
        return participation.analysis_result
    except AnalysisResult.DoesNotExist:
        return None


def _analysis_values(analysis_result) -> list:
    if analysis_result is None:
        return ["", "", "", "", ""]
    return [
        analysis_result.total_attempts,
        analysis_result.valid_attempts,
        analysis_result.correct_attempts,
        analysis_result.mean_reaction_time_ms,
        analysis_result.median_reaction_time_ms,
    ]


def _response_value(response):
    if response is None:
        return ""
    if response.numeric_value is not None:
        return response.numeric_value
    if response.boolean_value is not None:
        return _yes_no(response.boolean_value)
    if response.variable_option_id is not None:
        return response.variable_option.value
    selected_options = getattr(response, "export_selected_options", None)
    if selected_options is None:
        selected_options = response.selected_options.order_by("order", "pk")
    if selected_options:
        return "; ".join(option.value for option in selected_options)
    return ""


def _local_datetime(value) -> str:
    if value is None:
        return ""
    return timezone.localtime(value).strftime("%d/%m/%Y %H:%M:%S")


def _yes_no(value: bool) -> str:
    return "S\u00ed" if value else "No"


def _response_label(value: str) -> str:
    return {
        "LEFT": "Izquierda",
        "RIGHT": "Derecha",
    }.get(value, value)


def _format_number(value, *, digits=2) -> str:
    if value is None:
        return ""
    formatted = f"{value:.{digits}f}"
    return formatted.rstrip("0").rstrip(".").replace(".", ",")


def _format_percentage(value) -> str:
    if value is None:
        return ""
    return f"{_format_number(value)} %"


def _format_milliseconds(value) -> str:
    if value is None:
        return ""
    return f"{_format_number(value)} ms"


def _csv_correlation_interpretation(metric) -> str:
    if metric["status"] != "GENERATED":
        return metric["interpretation"]
    if metric["coefficient"] == 0:
        return "Sin relaci\u00f3n lineal apreciable"
    return f'{metric["direction"].capitalize()} {metric["strength"]}'
