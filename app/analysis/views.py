"""Public views for completed individual analysis results."""

import uuid

from django.shortcuts import get_object_or_404, render
from django.views.decorators.http import require_GET

from core.choices import ParticipationStatus
from participations.models import Participation

from .models import AnalysisResult


BROWSER_TOKEN_SESSION_KEY = "chronex_browser_token"


@require_GET
def result(request, pk):
    """Show an analysis only to the browser that owns the participation."""

    stored_token = request.session.get(BROWSER_TOKEN_SESSION_KEY)
    try:
        browser_token = uuid.UUID(str(stored_token))
    except (ValueError, TypeError, AttributeError):
        browser_token = None

    participation = get_object_or_404(
        Participation.objects.select_related("experiment"),
        pk=pk,
        browser_token=browser_token,
        status=ParticipationStatus.COMPLETED,
    )
    analysis_result = get_object_or_404(
        AnalysisResult,
        participation=participation,
    )
    return render(
        request,
        "analysis/result.html",
        {
            "participation": participation,
            "experiment": participation.experiment,
            "analysis_result": analysis_result,
            "invalid_attempts": (
                analysis_result.total_attempts
                - analysis_result.valid_attempts
            ),
            "has_visible_metrics": any(
                (
                    participation.experiment.show_average,
                    participation.experiment.show_median,
                    participation.experiment.show_minimum,
                    participation.experiment.show_maximum,
                    participation.experiment.show_valid_attempts,
                    participation.experiment.show_invalid_attempts,
                )
            ),
        },
    )
