"""URL routes for the public reaction-test flow."""

from django.urls import path

from . import views


app_name = "reaction_test"

urlpatterns = [
    path(
        "participation/<int:pk>/practice/",
        views.practice,
        name="practice",
    ),
    path(
        "participation/<int:pk>/practice/next/",
        views.practice_next,
        name="practice_next",
    ),
    path(
        "participation/<int:pk>/practice/respond/",
        views.practice_respond,
        name="practice_respond",
    ),
    path(
        "participation/<int:pk>/practice/complete/",
        views.practice_complete,
        name="practice_complete",
    ),
    path(
        "participation/<int:pk>/official/",
        views.official,
        name="official",
    ),
    path(
        "participation/<int:pk>/official/next/",
        views.official_next,
        name="official_next",
    ),
    path(
        "participation/<int:pk>/official/respond/",
        views.official_respond,
        name="official_respond",
    ),
    path(
        "participation/<int:pk>/official/complete/",
        views.official_complete,
        name="official_complete",
    ),
]
