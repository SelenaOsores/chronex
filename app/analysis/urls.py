"""URL routes for individual analysis results."""

from django.urls import path

from . import views


app_name = "analysis"

urlpatterns = [
    path(
        "participation/<int:pk>/analysis/",
        views.result,
        name="result",
    ),
]
