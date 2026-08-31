from django.contrib import admin
from django.urls import include, path

urlpatterns = [
    path("admin/", admin.site.urls),
    path("administration/", include("administration.urls")),
    path("accounts/", include("accounts.urls")),
    path("exports/", include("exports.urls")),
    path("", include("experiments.urls")),
    path("", include("analysis.urls")),
    path("", include("participations.urls")),
    path("", include("reaction_test.urls")),
    path("", include("core.urls")),
]
