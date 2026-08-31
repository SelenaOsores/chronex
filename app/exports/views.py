"""Authenticated download views for Chronex CSV exports."""

from django.contrib.auth.decorators import login_required
from django.http import HttpResponse
from django.shortcuts import get_object_or_404

from audit.models import AuditAction
from audit.services import record_audit_event
from core.choices import ExperimentStatus
from experiments.models import Experiment

from .services import (
    analysis_results_export_filename,
    build_analysis_results_csv,
    build_official_attempts_csv,
    build_participations_csv,
    official_attempts_export_filename,
    participations_export_filename,
)


def _csv_download(content, filename):
    response = HttpResponse(
        content,
        content_type="text/csv; charset=utf-8",
    )
    response["Content-Disposition"] = f'attachment; filename="{filename}"'
    return response


@login_required
def export_participations(request, pk):
    """Download the completed-participation summary for an owned experiment."""

    experiment = get_object_or_404(
        Experiment,
        pk=pk,
        researcher=request.user,
    )
    csv_content = build_participations_csv(experiment)
    filename = participations_export_filename(experiment)

    record_audit_event(
        action=AuditAction.EXPORT_GENERATED,
        request=request,
        experiment=experiment,
        metadata={
            "export_type": "participations",
            "format": "csv",
        },
    )

    response = HttpResponse(
        csv_content,
        content_type="text/csv; charset=utf-8",
    )
    response["Content-Disposition"] = f'attachment; filename="{filename}"'
    return response


@login_required
def export_official_attempts(request, pk):
    """Download official attempts for an experiment owned by the requester."""

    experiment = get_object_or_404(
        Experiment,
        pk=pk,
        researcher=request.user,
    )
    csv_content = build_official_attempts_csv(experiment)
    filename = official_attempts_export_filename(experiment)

    record_audit_event(
        action=AuditAction.EXPORT_GENERATED,
        request=request,
        experiment=experiment,
        metadata={
            "export_type": "official_attempts",
            "format": "csv",
        },
    )

    response = HttpResponse(
        csv_content,
        content_type="text/csv; charset=utf-8",
    )
    response["Content-Disposition"] = f'attachment; filename="{filename}"'
    return response


@login_required
def export_analysis_results(request, pk):
    """Download the readable analytical report for an owned experiment."""

    experiment = get_object_or_404(
        Experiment,
        pk=pk,
        researcher=request.user,
        status__in=(
            ExperimentStatus.ACTIVE,
            ExperimentStatus.FINISHED,
            ExperimentStatus.CONSOLIDATED,
            ExperimentStatus.ARCHIVED,
        ),
    )
    csv_content = build_analysis_results_csv(experiment)
    filename = analysis_results_export_filename(experiment)
    record_audit_event(
        action=AuditAction.EXPORT_GENERATED,
        request=request,
        experiment=experiment,
        metadata={
            "export_type": "analysis_results",
            "format": "csv",
        },
    )
    return _csv_download(csv_content, filename)
