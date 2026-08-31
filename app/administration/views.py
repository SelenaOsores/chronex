"""Views for Chronex's functional administration interface."""

from django.contrib import messages
from django.contrib.auth import get_user_model
from django.core.exceptions import ValidationError
from django.db.models import Count, Q
from django.http import HttpResponseRedirect
from django.shortcuts import get_object_or_404
from django.urls import reverse
from django.utils.dateparse import parse_date
from django.views import View
from django.views.generic import DetailView, FormView, ListView, TemplateView

from accounts.mixins import AdminRequiredMixin
from audit.models import AuditAction, AuditEvent
from core.choices import ExperimentStatus, UserRole
from core.pagination import LenientPaginationMixin
from experiments.models import Experiment

from .forms import ResearcherCreationForm, ResearcherUpdateForm
from .queries import (
    get_experiment_status_counts,
    get_experiment_supervision,
    get_researcher_summary,
)
from .services import (
    create_researcher,
    set_researcher_active_state,
    update_researcher,
)


User = get_user_model()


def _add_validation_errors(form, error):
    """Attach a model/service ValidationError to a bound form."""

    if hasattr(error, "message_dict"):
        for field, messages_list in error.message_dict.items():
            target_field = field if field in form.fields else None
            for message in messages_list:
                form.add_error(target_field, message)
        return
    for message in error.messages:
        form.add_error(None, message)


class AdministrationDashboardView(AdminRequiredMixin, TemplateView):
    template_name = "administration/dashboard.html"

    def get_context_data(self, **kwargs):
        context = super().get_context_data(**kwargs)
        researcher_summary = get_researcher_summary()
        counts = get_experiment_status_counts()
        search_query = self.request.GET.get("q", "").strip()
        requested_status = self.request.GET.get("status", "").strip()
        status_filter = (
            requested_status
            if requested_status in ExperimentStatus.values
            else ""
        )
        context.update(
            {
                "active_researchers": researcher_summary.active_researchers,
                "inactive_researchers": researcher_summary.inactive_researchers,
                "experiment_total": sum(counts.values()),
                "experiment_status_counts": [
                    {
                        "value": status.value,
                        "label": status.label,
                        "count": counts.get(status.value, 0),
                    }
                    for status in ExperimentStatus
                ],
                "recent_experiments": get_experiment_supervision(
                    search=search_query,
                    status=status_filter,
                    limit=8,
                ),
                "dashboard_search_query": search_query,
                "dashboard_status_filter": status_filter,
                "experiment_statuses": ExperimentStatus.choices,
                "recent_audit_events": AuditEvent.objects.select_related(
                    "actor", "experiment", "participation"
                )[:8],
            }
        )
        return context


class ResearcherListView(
    AdminRequiredMixin,
    LenientPaginationMixin,
    ListView,
):
    template_name = "administration/user_list.html"
    context_object_name = "researchers"
    paginate_by = 20

    def get_queryset(self):
        queryset = User.objects.filter(role=UserRole.RESEARCHER)
        query = self.request.GET.get("q", "").strip()
        active = self.request.GET.get("active", "").strip()
        if query:
            queryset = queryset.filter(
                Q(email__icontains=query)
                | Q(first_name__icontains=query)
                | Q(last_name__icontains=query)
            )
        if active in {"1", "0"}:
            queryset = queryset.filter(is_active=active == "1")
        return queryset.order_by("last_name", "first_name", "email")

    def get_context_data(self, **kwargs):
        context = super().get_context_data(**kwargs)
        context["search_query"] = self.request.GET.get("q", "").strip()
        context["active_filter"] = self.request.GET.get("active", "").strip()
        return context


class ResearcherDetailView(AdminRequiredMixin, DetailView):
    template_name = "administration/user_detail.html"
    context_object_name = "researcher"

    def get_queryset(self):
        return User.objects.filter(role=UserRole.RESEARCHER).annotate(
            experiment_count=Count("experiments")
        )


class ResearcherCreateView(AdminRequiredMixin, FormView):
    template_name = "administration/user_form.html"
    form_class = ResearcherCreationForm

    def form_valid(self, form):
        try:
            researcher = create_researcher(
                actor=self.request.user,
                request=self.request,
                first_name=form.cleaned_data["first_name"],
                last_name=form.cleaned_data["last_name"],
                email=form.cleaned_data["email"],
                password=form.cleaned_data["password1"],
            )
        except ValidationError as exc:
            _add_validation_errors(form, exc)
            return self.form_invalid(form)
        messages.success(self.request, "El investigador fue creado correctamente.")
        return HttpResponseRedirect(
            reverse("administration:researcher_detail", args=[researcher.pk])
        )

    def get_context_data(self, **kwargs):
        context = super().get_context_data(**kwargs)
        context["form_title"] = "Crear investigador"
        context["submit_label"] = "Crear investigador"
        return context


class ResearcherUpdateView(AdminRequiredMixin, FormView):
    template_name = "administration/user_form.html"
    form_class = ResearcherUpdateForm

    def get_researcher(self):
        """Load the editable account after role authorization has run."""

        if not hasattr(self, "researcher"):
            self.researcher = get_object_or_404(
                User,
                pk=self.kwargs["pk"],
                role=UserRole.RESEARCHER,
            )
        return self.researcher

    def get_form_kwargs(self):
        kwargs = super().get_form_kwargs()
        kwargs["instance"] = self.get_researcher()
        return kwargs

    def form_valid(self, form):
        try:
            researcher = update_researcher(
                actor=self.request.user,
                target=self.get_researcher(),
                request=self.request,
                first_name=form.cleaned_data["first_name"],
                last_name=form.cleaned_data["last_name"],
                email=form.cleaned_data["email"],
            )
        except ValidationError as exc:
            _add_validation_errors(form, exc)
            return self.form_invalid(form)
        messages.success(self.request, "El investigador fue actualizado correctamente.")
        return HttpResponseRedirect(
            reverse("administration:researcher_detail", args=[researcher.pk])
        )

    def get_context_data(self, **kwargs):
        context = super().get_context_data(**kwargs)
        context.update(
            {
                "researcher": self.get_researcher(),
                "form_title": "Editar investigador",
                "submit_label": "Guardar cambios",
            }
        )
        return context


class ResearcherActiveStateView(AdminRequiredMixin, View):
    active_state = None
    success_message = ""

    def post(self, request, pk):
        researcher = get_object_or_404(
            User,
            pk=pk,
            role=UserRole.RESEARCHER,
        )
        set_researcher_active_state(
            actor=request.user,
            target=researcher,
            is_active=self.active_state,
            request=request,
        )
        messages.success(request, self.success_message)
        return HttpResponseRedirect(
            reverse("administration:researcher_detail", args=[researcher.pk])
        )


class ResearcherActivateView(ResearcherActiveStateView):
    active_state = True
    success_message = "El investigador fue activado correctamente."


class ResearcherDeactivateView(ResearcherActiveStateView):
    active_state = False
    success_message = "El investigador fue desactivado correctamente."


class AdministrationExperimentListView(
    AdminRequiredMixin,
    LenientPaginationMixin,
    ListView,
):
    template_name = "administration/experiment_list.html"
    context_object_name = "experiments"
    paginate_by = 20

    def get_queryset(self):
        queryset = Experiment.objects.select_related("researcher").annotate(
            participation_count=Count("participations")
        )
        query = self.request.GET.get("q", "").strip()
        status = self.request.GET.get("status", "").strip()
        if query:
            queryset = queryset.filter(
                Q(name__icontains=query)
                | Q(researcher__email__icontains=query)
                | Q(researcher__first_name__icontains=query)
                | Q(researcher__last_name__icontains=query)
            )
        if status in ExperimentStatus.values:
            queryset = queryset.filter(status=status)
        return queryset.order_by("-created_at", "-pk")

    def get_context_data(self, **kwargs):
        context = super().get_context_data(**kwargs)
        context.update(
            {
                "search_query": self.request.GET.get("q", "").strip(),
                "status_filter": self.request.GET.get("status", "").strip(),
                "experiment_statuses": ExperimentStatus.choices,
            }
        )
        return context


class AdministrationExperimentDetailView(AdminRequiredMixin, DetailView):
    template_name = "administration/experiment_detail.html"
    context_object_name = "experiment"

    def get_queryset(self):
        return (
            Experiment.objects.select_related("researcher")
            .prefetch_related("variables__options")
            .annotate(participation_count=Count("participations"))
        )

    def get_context_data(self, **kwargs):
        context = super().get_context_data(**kwargs)
        context["recent_participations"] = self.object.participations.select_related(
            "analysis_result"
        ).order_by("-start_time")[:10]
        return context


class AuditEventListView(
    AdminRequiredMixin,
    LenientPaginationMixin,
    ListView,
):
    template_name = "administration/audit_list.html"
    context_object_name = "audit_events"
    paginate_by = 25

    def get_queryset(self):
        queryset = AuditEvent.objects.select_related(
            "actor", "experiment", "participation"
        )
        action = self.request.GET.get("action", "").strip()
        query = self.request.GET.get("q", "").strip()
        experiment = self.request.GET.get("experiment", "").strip()
        date_from = parse_date(self.request.GET.get("date_from", ""))
        date_to = parse_date(self.request.GET.get("date_to", ""))
        if action in AuditAction.values:
            queryset = queryset.filter(action=action)
        if query:
            queryset = queryset.filter(
                Q(actor_identifier__icontains=query)
                | Q(experiment__name__icontains=query)
            )
        if experiment.isdigit():
            queryset = queryset.filter(experiment_id=int(experiment))
        if date_from:
            queryset = queryset.filter(created_at__date__gte=date_from)
        if date_to:
            queryset = queryset.filter(created_at__date__lte=date_to)
        return queryset.order_by("-created_at", "-pk")

    def get_context_data(self, **kwargs):
        context = super().get_context_data(**kwargs)
        context.update(
            {
                "audit_actions": AuditAction.choices,
                "action_filter": self.request.GET.get("action", "").strip(),
                "search_query": self.request.GET.get("q", "").strip(),
                "experiment_filter": self.request.GET.get("experiment", "").strip(),
                "date_from": self.request.GET.get("date_from", "").strip(),
                "date_to": self.request.GET.get("date_to", "").strip(),
            }
        )
        return context


class AuditEventDetailView(AdminRequiredMixin, DetailView):
    template_name = "administration/audit_detail.html"
    context_object_name = "audit_event"

    def get_queryset(self):
        return AuditEvent.objects.select_related(
            "actor", "experiment", "participation"
        )
