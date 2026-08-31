"""Routes for Chronex's functional administration interface."""

from django.urls import path

from . import views


app_name = "administration"

urlpatterns = [
    path("", views.AdministrationDashboardView.as_view(), name="dashboard"),
    path("researchers/", views.ResearcherListView.as_view(), name="researcher_list"),
    path("researchers/create/", views.ResearcherCreateView.as_view(), name="researcher_create"),
    path("researchers/<int:pk>/", views.ResearcherDetailView.as_view(), name="researcher_detail"),
    path("researchers/<int:pk>/edit/", views.ResearcherUpdateView.as_view(), name="researcher_update"),
    path("researchers/<int:pk>/activate/", views.ResearcherActivateView.as_view(), name="researcher_activate"),
    path("researchers/<int:pk>/deactivate/", views.ResearcherDeactivateView.as_view(), name="researcher_deactivate"),
    path("experiments/", views.AdministrationExperimentListView.as_view(), name="experiment_list"),
    path("experiments/<int:pk>/", views.AdministrationExperimentDetailView.as_view(), name="experiment_detail"),
    path("audit/", views.AuditEventListView.as_view(), name="audit_list"),
    path("audit/<int:pk>/", views.AuditEventDetailView.as_view(), name="audit_detail"),
]
