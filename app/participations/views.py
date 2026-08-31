"""Public views for starting and resuming anonymous participations."""

import uuid

from django.db import transaction
from django.shortcuts import get_object_or_404, redirect, render
from django.views.decorators.http import require_http_methods

from core.choices import ParticipationStatus
from experiments.models import Experiment

from .forms import ParticipationVariablesForm
from .models import Participation
from .services import (
    ExperimentUnavailableError,
    get_experiment_unavailability_reason,
    save_variable_responses,
    start_participation,
)


BROWSER_TOKEN_SESSION_KEY = "chronex_browser_token"


def _get_browser_token_from_session(request):
    """Return the browser UUID already stored in the session, if valid."""

    stored_token = request.session.get(BROWSER_TOKEN_SESSION_KEY)
    try:
        return uuid.UUID(str(stored_token))
    except (ValueError, TypeError, AttributeError):
        return None


def _get_or_create_browser_token(request):
    """Return the stable anonymous browser UUID stored in the session."""

    browser_token = _get_browser_token_from_session(request)
    if browser_token is not None:
        return browser_token

    browser_token = uuid.uuid4()
    request.session[BROWSER_TOKEN_SESSION_KEY] = str(browser_token)
    return browser_token


def _render_unavailable(request, experiment, reason):
    """Render the public unavailable response without exposing internals."""

    return render(
        request,
        "participations/experiment_unavailable.html",
        {"experiment": experiment, "reason": reason},
        status=403,
    )


def _get_owned_participation(request, pk, **filters):
    """Return a participation only when the current browser owns it."""

    browser_token = _get_browser_token_from_session(request)

    return get_object_or_404(
        Participation,
        pk=pk,
        browser_token=browser_token,
        **filters,
    )


@require_http_methods(["GET", "POST"])
def public_experiment(request, public_token):
    """Show an experiment and start or resume an anonymous participation."""

    experiment = get_object_or_404(Experiment, public_token=public_token)

    browser_token = _get_browser_token_from_session(request)
    browser_participations = Participation.objects.none()
    if browser_token is not None:
        browser_participations = Participation.objects.filter(
            experiment=experiment,
            browser_token=browser_token,
        )

        if browser_participations.filter(
            status=ParticipationStatus.COMPLETED
        ).exists():
            return _render_unavailable(
                request,
                experiment,
                "ALREADY_COMPLETED",
            )

    existing_participation = (
        browser_participations.filter(
            status=ParticipationStatus.INCOMPLETE
        )
        .order_by("-start_time", "-pk")
        .first()
    )

    if existing_participation is None:
        reason = get_experiment_unavailability_reason(experiment)
        if reason is not None:
            return _render_unavailable(request, experiment, reason)

    if request.method == "POST":
        browser_token = _get_or_create_browser_token(request)

        with transaction.atomic():
            experiment = Experiment.objects.select_for_update().get(
                pk=experiment.pk
            )
            browser_participations = Participation.objects.filter(
                experiment=experiment,
                browser_token=browser_token,
            )
            if browser_participations.filter(
                status=ParticipationStatus.COMPLETED
            ).exists():
                return _render_unavailable(
                    request,
                    experiment,
                    "ALREADY_COMPLETED",
                )

            participation = (
                browser_participations.filter(
                    status=ParticipationStatus.INCOMPLETE
                )
                .order_by("-start_time", "-pk")
                .first()
            )
            if participation is None:
                reason = get_experiment_unavailability_reason(experiment)
                if reason is not None:
                    return _render_unavailable(
                        request,
                        experiment,
                        reason,
                    )
                try:
                    participation = start_participation(
                        experiment,
                        browser_token=browser_token,
                        request=request,
                    )
                except ExperimentUnavailableError as error:
                    return _render_unavailable(
                        request,
                        experiment,
                        error.reason,
                    )

        return redirect(
            "participations:variables",
            pk=participation.pk,
        )

    return render(
        request,
        "participations/public_experiment.html",
        {
            "experiment": experiment,
            "existing_participation": existing_participation,
        },
    )


@require_http_methods(["GET", "POST"])
def participation_variables(request, pk):
    """Collect all configured experiment variables for a participation."""

    participation = _get_owned_participation(
        request,
        pk,
        status=ParticipationStatus.INCOMPLETE,
    )
    if request.method == "POST":
        form = ParticipationVariablesForm(participation, request.POST)
        if form.is_valid():
            save_variable_responses(participation, form.cleaned_data)
            return redirect(
                "participations:participation_ready",
                pk=participation.pk,
            )
    else:
        form = ParticipationVariablesForm(participation)

    return render(
        request,
        "participations/variables_form.html",
        {
            "form": form,
            "participation": participation,
            "experiment": participation.experiment,
        },
    )


def participation_ready(request, pk):
    """Show the temporary ready step to the participation's browser."""

    participation = _get_owned_participation(
        request,
        pk,
        status=ParticipationStatus.INCOMPLETE,
    )

    variable_count = participation.experiment.variables.count()
    response_count = participation.variable_responses.count()

    if response_count != variable_count:
        return redirect(
            "participations:variables",
            pk=participation.pk,
        )

    return render(
        request,
        "participations/participation_ready.html",
        {"participation": participation},
    )
