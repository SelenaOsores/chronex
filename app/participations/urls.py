"""URL routes for public participation flows."""

from django.urls import path

from . import views


app_name = "participations"

urlpatterns = [
    path(
        "join/<uuid:public_token>/",
        views.public_experiment,
        name="public_experiment",
    ),
    path(
        "participation/<int:pk>/variables/",
        views.participation_variables,
        name="variables",
    ),
    path(
        "participation/<int:pk>/ready/",
        views.participation_ready,
        name="participation_ready",
    ),
]
