"""URL routes for CSV downloads."""

from django.urls import path

from . import views


app_name = "exports"

urlpatterns = [
    path(
        "experiments/<int:pk>/participations.csv",
        views.export_participations,
        name="participations",
    ),
    path(
        "experiments/<int:pk>/official-attempts.csv",
        views.export_official_attempts,
        name="official_attempts",
    ),
    path(
        "experiments/<int:pk>/analysis.csv",
        views.export_analysis_results,
        name="analysis_results",
    ),
]
