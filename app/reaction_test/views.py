"""Public views for the reaction-test practice flow."""

import json
import uuid
from datetime import timedelta
from secrets import choice, randbelow

from django.core.exceptions import ValidationError
from django.db import transaction
from django.http import JsonResponse
from django.shortcuts import get_object_or_404, redirect, render
from django.urls import reverse
from django.utils import timezone
from django.views.decorators.http import require_GET, require_POST

from core.choices import ParticipationStatus
from participations.models import Participation
from participations.services import finish_participation

from .models import AttemptPhase, ReactionAttempt
from .services import record_reaction_attempt


BROWSER_TOKEN_SESSION_KEY = "chronex_browser_token"
MAX_TECHNICAL_REACTION_TIME_MS = 60_000
VALID_RESPONSES = {"LEFT", "RIGHT"}


def _practice_state_key(participation_pk):
    """Return the session key for one participation's active stimulus."""

    return f"chronex_practice_state_{participation_pk}"


def _official_state_key(participation_pk):
    """Return the session key for one official active stimulus."""

    return f"chronex_official_state_{participation_pk}"


def _get_owned_participation(request, pk, *, statuses, for_update=False):
    """Return an owned participation in one of the admitted statuses."""

    stored_token = request.session.get(BROWSER_TOKEN_SESSION_KEY)
    try:
        browser_token = uuid.UUID(str(stored_token))
    except (ValueError, TypeError, AttributeError):
        browser_token = None

    queryset = Participation.objects
    if for_update:
        queryset = queryset.select_for_update()

    return get_object_or_404(
        queryset,
        pk=pk,
        browser_token=browser_token,
        status__in=statuses,
    )


def _get_owned_incomplete_participation(request, pk, *, for_update=False):
    """Return an incomplete participation owned by the current browser."""

    return _get_owned_participation(
        request,
        pk,
        statuses=(ParticipationStatus.INCOMPLETE,),
        for_update=for_update,
    )


def _variables_are_complete(participation):
    """Return whether every configured variable has one response."""

    variable_count = participation.experiment.variables.count()
    response_count = participation.variable_responses.count()
    return variable_count == response_count


def _variables_redirect(participation):
    """Redirect to the dynamic variables step."""

    return redirect("participations:variables", pk=participation.pk)


def _practice_attempts(participation):
    """Return the persisted practice attempts for a participation."""

    return participation.reaction_attempts.filter(phase=AttemptPhase.PRACTICE)


def _official_attempts(participation):
    """Return the persisted official attempts for a participation."""

    return participation.reaction_attempts.filter(phase=AttemptPhase.OFFICIAL)


def _practice_is_complete(participation):
    """Return whether the configured practice phase has been completed."""

    return (
        _practice_attempts(participation).count()
        >= participation.experiment.practice_attempts
    )


def _official_prerequisite_redirect(participation):
    """Redirect to the first incomplete prerequisite, when one exists."""

    if not _variables_are_complete(participation):
        return _variables_redirect(participation)
    if not _practice_is_complete(participation):
        return redirect("reaction_test:practice", pk=participation.pk)
    return None


@require_GET
def practice(request, pk):
    """Render the practice interface for an owned participation."""

    participation = _get_owned_incomplete_participation(request, pk)
    if not _variables_are_complete(participation):
        return _variables_redirect(participation)

    completed_attempts = _practice_attempts(participation).count()
    total_attempts = participation.experiment.practice_attempts
    if completed_attempts >= total_attempts:
        return redirect("reaction_test:practice_complete", pk=participation.pk)

    request.session.pop(_practice_state_key(participation.pk), None)
    return render(
        request,
        "reaction_test/practice.html",
        {
            "participation": participation,
            "completed_attempts": completed_attempts,
            "total_attempts": total_attempts,
        },
    )


def _next_stimulus_response(
    request,
    participation,
    *,
    attempts,
    total_attempts,
    state_key,
    complete_url,
):
    """Create or reuse a server-issued stimulus for either test phase."""

    completed_attempts = attempts.count()
    if completed_attempts >= total_attempts:
        return JsonResponse(
            {"complete": True, "redirect_url": complete_url}
        )

    active_stimulus = request.session.get(state_key)

    expected_stimulus_number = completed_attempts + 1

    active_stimulus_is_valid = (
        isinstance(active_stimulus, dict)
        and type(active_stimulus.get("stimulus_number")) is int
        and active_stimulus.get("stimulus_number") == expected_stimulus_number
        and active_stimulus.get("expected_response") in VALID_RESPONSES
    )

    if not active_stimulus_is_valid:
        active_stimulus = {
            "stimulus_number": expected_stimulus_number,
            "expected_response": choice(("LEFT", "RIGHT")),
        }
        request.session[state_key] = active_stimulus

    minimum_wait = participation.experiment.min_wait_time_ms
    maximum_wait = participation.experiment.max_wait_time_ms
    wait_time_ms = minimum_wait + randbelow(
        maximum_wait - minimum_wait + 1
    )

    return JsonResponse(
        {
            "complete": False,
            "stimulus_number": active_stimulus["stimulus_number"],
            "expected_response": active_stimulus["expected_response"],
            "wait_time_ms": wait_time_ms,
        }
    )


@require_POST
def practice_next(request, pk):
    """Create or return the active randomized practice stimulus."""

    participation = _get_owned_incomplete_participation(request, pk)
    if not _variables_are_complete(participation):
        return _variables_redirect(participation)

    return _next_stimulus_response(
        request,
        participation,
        attempts=_practice_attempts(participation),
        total_attempts=participation.experiment.practice_attempts,
        state_key=_practice_state_key(participation.pk),
        complete_url=reverse(
            "reaction_test:practice_complete",
            kwargs={"pk": participation.pk},
        ),
    )


def _parse_response_payload(request):
    """Return validated response input or ``None`` for invalid JSON/data."""

    try:
        payload = json.loads(request.body)
    except (json.JSONDecodeError, UnicodeDecodeError):
        return None

    if not isinstance(payload, dict):
        return None

    participant_response = payload.get("participant_response")
    reaction_time_ms = payload.get("reaction_time_ms")
    if participant_response not in VALID_RESPONSES:
        return None
    if type(reaction_time_ms) is not int:
        return None
    if not 0 < reaction_time_ms <= MAX_TECHNICAL_REACTION_TIME_MS:
        return None

    return participant_response, reaction_time_ms


def _record_phase_response(
    request,
    pk,
    *,
    phase,
    attempts_getter,
    total_attempts_attribute,
    state_key_getter,
    complete_url_name,
    practice_required=False,
    finish_on_complete=False,
):
    """Validate and persist one response for either reaction-test phase."""

    participation = _get_owned_incomplete_participation(request, pk)
    if not _variables_are_complete(participation):
        return _variables_redirect(participation)
    if practice_required and not _practice_is_complete(participation):
        return redirect("reaction_test:practice", pk=participation.pk)

    payload = _parse_response_payload(request)
    if payload is None:
        return JsonResponse({"error": "Invalid response."}, status=400)
    participant_response, reaction_time_ms = payload
    state_key = state_key_getter(participation.pk)

    with transaction.atomic():
        participation = _get_owned_incomplete_participation(
            request,
            pk,
            for_update=True,
        )
        if not _variables_are_complete(participation):
            return _variables_redirect(participation)
        if practice_required and not _practice_is_complete(participation):
            return redirect("reaction_test:practice", pk=participation.pk)

        attempts = attempts_getter(participation)
        completed_before_response = attempts.count()
        expected_stimulus_number = completed_before_response + 1

        active_stimulus = request.session.get(state_key)
        if not isinstance(active_stimulus, dict):
            return JsonResponse(
                {"error": "No active stimulus."},
                status=409,
            )

        stimulus_number = active_stimulus.get("stimulus_number")
        expected_response = active_stimulus.get("expected_response")

        if (
            type(stimulus_number) is not int
            or stimulus_number != expected_stimulus_number
            or expected_response not in VALID_RESPONSES
        ):
            return JsonResponse(
                {"error": "Invalid active stimulus."},
                status=409,
            )

        total_attempts = getattr(
            participation.experiment,
            total_attempts_attribute,
        )

        if completed_before_response >= total_attempts:
            return JsonResponse(
                {"error": "Attempt limit reached."},
                status=409,
            )

        if ReactionAttempt.objects.filter(
            participation=participation,
            phase=phase,
            stimulus_number=stimulus_number,
        ).exists():
            return JsonResponse(
                {"error": "Stimulus already answered."},
                status=409,
            )


        started_at = timezone.now()
        responded_at = started_at + timedelta(milliseconds=reaction_time_ms)
        try:
            attempt = record_reaction_attempt(
                participation,
                stimulus_number=stimulus_number,
                expected_response=expected_response,
                participant_response=participant_response,
                started_at=started_at,
                responded_at=responded_at,
                phase=phase,
            )
        except ValidationError:
            return JsonResponse({"error": "Invalid response."}, status=400)

        completed_attempts = attempts_getter(participation).count()
        complete = completed_attempts >= total_attempts
        if complete and finish_on_complete:
            finish_participation(participation, request=request)
        request.session.pop(state_key, None)

    response_data = {
        "saved": True,
        "correct": attempt.correct,
        "is_valid": attempt.is_valid,
        "reaction_time_ms": attempt.reaction_time_ms,
        "completed_attempts": completed_attempts,
        "total_attempts": total_attempts,
        "complete": complete,
    }
    if complete:
        response_data["redirect_url"] = reverse(
            complete_url_name,
            kwargs={"pk": participation.pk},
        )
    return JsonResponse(response_data)


@require_POST
def practice_respond(request, pk):
    """Persist the response to the current server-issued practice stimulus."""

    return _record_phase_response(
        request,
        pk,
        phase=AttemptPhase.PRACTICE,
        attempts_getter=_practice_attempts,
        total_attempts_attribute="practice_attempts",
        state_key_getter=_practice_state_key,
        complete_url_name="reaction_test:practice_complete",
    )


@require_GET
def practice_complete(request, pk):
    """Render the practice-complete page after all attempts are stored."""

    participation = _get_owned_incomplete_participation(request, pk)
    if not _variables_are_complete(participation):
        return _variables_redirect(participation)

    completed_attempts = _practice_attempts(participation).count()
    if completed_attempts < participation.experiment.practice_attempts:
        return redirect("reaction_test:practice", pk=participation.pk)

    return render(
        request,
        "reaction_test/practice_complete.html",
        {"participation": participation},
    )


@require_GET
def official(request, pk):
    """Render the official reaction-test interface."""

    participation = _get_owned_incomplete_participation(request, pk)
    prerequisite_redirect = _official_prerequisite_redirect(participation)
    if prerequisite_redirect is not None:
        return prerequisite_redirect

    completed_attempts = _official_attempts(participation).count()
    total_attempts = participation.experiment.official_attempts
    if completed_attempts >= total_attempts:
        return redirect("reaction_test:official_complete", pk=participation.pk)

    request.session.pop(_official_state_key(participation.pk), None)
    return render(
        request,
        "reaction_test/official.html",
        {
            "participation": participation,
            "completed_attempts": completed_attempts,
            "total_attempts": total_attempts,
        },
    )


@require_POST
def official_next(request, pk):
    """Create or return the active randomized official stimulus."""

    participation = _get_owned_incomplete_participation(request, pk)
    prerequisite_redirect = _official_prerequisite_redirect(participation)
    if prerequisite_redirect is not None:
        return prerequisite_redirect

    return _next_stimulus_response(
        request,
        participation,
        attempts=_official_attempts(participation),
        total_attempts=participation.experiment.official_attempts,
        state_key=_official_state_key(participation.pk),
        complete_url=reverse(
            "reaction_test:official_complete",
            kwargs={"pk": participation.pk},
        ),
    )


@require_POST
def official_respond(request, pk):
    """Persist one official response and finish after the last attempt."""

    return _record_phase_response(
        request,
        pk,
        phase=AttemptPhase.OFFICIAL,
        attempts_getter=_official_attempts,
        total_attempts_attribute="official_attempts",
        state_key_getter=_official_state_key,
        complete_url_name="analysis:result",
        practice_required=True,
        finish_on_complete=True,
    )


@require_GET
def official_complete(request, pk):
    """Recover finalization after all official attempts have been stored."""

    with transaction.atomic():
        participation = _get_owned_participation(
            request,
            pk,
            statuses=(
                ParticipationStatus.INCOMPLETE,
                ParticipationStatus.COMPLETED,
            ),
            for_update=True,
        )
        if participation.status == ParticipationStatus.INCOMPLETE:
            prerequisite_redirect = _official_prerequisite_redirect(
                participation
            )
            if prerequisite_redirect is not None:
                return prerequisite_redirect
            if (
                _official_attempts(participation).count()
                < participation.experiment.official_attempts
            ):
                return redirect(
                    "reaction_test:official",
                    pk=participation.pk,
                )
            finish_participation(participation, request=request)

        request.session.pop(_official_state_key(participation.pk), None)

    return redirect("analysis:result", pk=participation.pk)
