"""Authenticated web views for researcher experiments."""

from django.contrib import messages
from django.core.exceptions import PermissionDenied, ValidationError
from django.core.paginator import Paginator
from django.db.models import Count
from django.shortcuts import get_object_or_404, redirect
from django.urls import reverse, reverse_lazy
from django.views import View
from django.views.generic import FormView
from django.views.generic import ListView
from django.views.generic import TemplateView

from accounts.mixins import ResearcherRequiredMixin
from analysis.services import (
    build_experiment_results,
    build_variable_relationship_analysis,
    get_experiment_participation_rows,
)
from core.choices import ExperimentStatus
from core.constants import (
    ARCHIVED_EXPERIMENTS_PAGE_SIZE,
    EXPERIMENTS_PAGE_SIZE,
    RESULTS_PARTICIPATIONS_PAGE_SIZE,
)
from core.pagination import (
    LenientPaginationMixin,
    get_elided_page_range,
    get_page,
)
from participations.models import Participation
from participations.services import (
    exclude_participation_from_analysis,
    include_participation_in_analysis,
)

from .forms import (
    ExperimentForm,
    PublishedExperimentOperationalForm,
    VariableForm,
    VariableOptionForm,
)
from .models import Experiment, Variable, VariableOption
from .services import (
    archive_experiment,
    consolidate_experiment,
    create_variable,
    create_variable_option,
    create_experiment,
    delete_variable,
    delete_variable_option,
    finish_experiment,
    publish_experiment,
    unarchive_experiment,
    update_experiment,
    update_published_experiment_operations,
    update_variable,
    update_variable_option,
)


def _add_validation_errors(form, error):
    """Copy a domain ``ValidationError`` to a web form."""

    if hasattr(error, "message_dict"):
        for field_name, field_errors in error.message_dict.items():
            target = field_name if field_name in form.fields else None
            for field_error in field_errors:
                form.add_error(target, field_error)
        return
    for field_error in error.messages:
        form.add_error(None, field_error)


def _build_paginated_participation_rows(participations):
    """Adapt an already paginated queryset to the existing template contract."""

    return [
        {
            "participation": participation,
            "valid_attempts": participation.result_valid_attempts,
            "accuracy_percentage": (
                participation.result_accuracy_percentage
            ),
            "mean_reaction_time_ms": (
                participation.result_mean_reaction_time_ms
            ),
        }
        for participation in participations
    ]


class OwnedExperimentConfigurationMixin:
    """Resolve an experiment and nested configuration through its owner."""

    def get_experiment(self):
        if not hasattr(self, "experiment"):
            self.experiment = get_object_or_404(
                Experiment.objects.filter(researcher=self.request.user),
                pk=self.kwargs["experiment_pk"],
            )
        return self.experiment

    def get_variable(self):
        if not hasattr(self, "variable"):
            self.variable = get_object_or_404(
                Variable.objects.filter(experiment=self.get_experiment()),
                pk=self.kwargs["variable_pk"],
            )
        return self.variable

    def get_option(self):
        if not hasattr(self, "option"):
            self.option = get_object_or_404(
                VariableOption.objects.filter(variable=self.get_variable()),
                pk=self.kwargs["option_pk"],
            )
        return self.option


class DraftExperimentConfigurationMixin:
    """Reject every configuration write after the draft stage."""

    configuration_error_message = (
        "Las variables solo pueden modificarse mientras el experimento está "
        "en borrador."
    )

    def dispatch(self, request, *args, **kwargs):
        if self.get_experiment().status != ExperimentStatus.DRAFT:
            raise PermissionDenied(self.configuration_error_message)
        return super().dispatch(request, *args, **kwargs)


class VariableListView(
    ResearcherRequiredMixin,
    OwnedExperimentConfigurationMixin,
    TemplateView,
):
    """Show an owned experiment's variables in edit or read-only mode."""

    template_name = "experiments/variable_list.html"

    def get_context_data(self, **kwargs):
        context = super().get_context_data(**kwargs)
        experiment = self.get_experiment()
        context.update(
            {
                "experiment": experiment,
                "variables": experiment.variables.prefetch_related(
                    "options"
                ).all(),
                "is_editable": experiment.status == ExperimentStatus.DRAFT,
            }
        )
        return context


class VariableFormViewMixin(
    DraftExperimentConfigurationMixin,
    OwnedExperimentConfigurationMixin,
):
    """Shared form behavior for variable configuration pages."""

    template_name = "experiments/variable_form.html"
    form_class = VariableForm

    def get_success_url(self):
        return reverse_lazy(
            "experiments:variables",
            kwargs={"experiment_pk": self.get_experiment().pk},
        )

    def get_context_data(self, **kwargs):
        context = super().get_context_data(**kwargs)
        context["experiment"] = self.get_experiment()
        return context


class VariableCreateView(
    ResearcherRequiredMixin,
    VariableFormViewMixin,
    FormView,
):
    """Create a variable through the domain service."""

    def get_context_data(self, **kwargs):
        context = super().get_context_data(**kwargs)
        context.update(
            {
                "page_title": "Agregar variable",
                "submit_label": "Crear variable",
            }
        )
        return context

    def form_valid(self, form):
        try:
            create_variable(
                experiment=self.get_experiment(),
                actor=self.request.user,
                variable_type=form.cleaned_data.pop("type"),
                **form.cleaned_data,
            )
        except ValidationError as error:
            _add_validation_errors(form, error)
            return self.form_invalid(form)
        messages.success(self.request, "La variable se creó correctamente.")
        return super().form_valid(form)


class VariableUpdateView(
    ResearcherRequiredMixin,
    VariableFormViewMixin,
    FormView,
):
    """Update a nested variable through the domain service."""

    def get_form_kwargs(self):
        kwargs = super().get_form_kwargs()
        kwargs["instance"] = self.get_variable()
        return kwargs

    def get_context_data(self, **kwargs):
        context = super().get_context_data(**kwargs)
        context.update(
            {
                "variable": self.get_variable(),
                "page_title": "Editar variable",
                "submit_label": "Guardar cambios",
            }
        )
        return context

    def form_valid(self, form):
        try:
            update_variable(
                variable=self.get_variable(),
                actor=self.request.user,
                variable_type=form.cleaned_data.pop("type"),
                **form.cleaned_data,
            )
        except ValidationError as error:
            _add_validation_errors(form, error)
            return self.form_invalid(form)
        messages.success(self.request, "La variable se actualizó correctamente.")
        return super().form_valid(form)


class VariableDeleteView(
    ResearcherRequiredMixin,
    DraftExperimentConfigurationMixin,
    OwnedExperimentConfigurationMixin,
    View,
):
    """Delete a nested variable exclusively through POST."""

    http_method_names = ["post"]

    def post(self, request, *args, **kwargs):
        delete_variable(variable=self.get_variable(), actor=request.user)
        messages.success(request, "La variable se eliminó correctamente.")
        return redirect(
            "experiments:variables",
            experiment_pk=self.get_experiment().pk,
        )


class VariableOptionFormViewMixin(
    DraftExperimentConfigurationMixin,
    OwnedExperimentConfigurationMixin,
):
    """Shared behavior for forms editing nested variable options."""

    template_name = "experiments/variable_option_form.html"
    form_class = VariableOptionForm
    configuration_error_message = (
        "Las opciones no pueden modificarse después de publicar el "
        "experimento."
    )

    def get_success_url(self):
        return reverse_lazy(
            "experiments:variables",
            kwargs={"experiment_pk": self.get_experiment().pk},
        )

    def get_context_data(self, **kwargs):
        context = super().get_context_data(**kwargs)
        context.update(
            {
                "experiment": self.get_experiment(),
                "variable": self.get_variable(),
            }
        )
        return context


class VariableOptionCreateView(
    ResearcherRequiredMixin,
    VariableOptionFormViewMixin,
    FormView,
):
    """Create an option for an owned choice variable."""

    def get_context_data(self, **kwargs):
        context = super().get_context_data(**kwargs)
        context.update(
            {
                "page_title": "Agregar opción",
                "submit_label": "Crear opción",
            }
        )
        return context

    def form_valid(self, form):
        try:
            create_variable_option(
                variable=self.get_variable(),
                actor=self.request.user,
                **form.cleaned_data,
            )
        except ValidationError as error:
            _add_validation_errors(form, error)
            return self.form_invalid(form)
        messages.success(self.request, "La opción se creó correctamente.")
        return super().form_valid(form)


class VariableOptionUpdateView(
    ResearcherRequiredMixin,
    VariableOptionFormViewMixin,
    FormView,
):
    """Update one option only within its URL variable chain."""

    def get_form_kwargs(self):
        kwargs = super().get_form_kwargs()
        kwargs["instance"] = self.get_option()
        return kwargs

    def get_context_data(self, **kwargs):
        context = super().get_context_data(**kwargs)
        context.update(
            {
                "option": self.get_option(),
                "page_title": "Editar opción",
                "submit_label": "Guardar cambios",
            }
        )
        return context

    def form_valid(self, form):
        try:
            update_variable_option(
                option=self.get_option(),
                actor=self.request.user,
                **form.cleaned_data,
            )
        except ValidationError as error:
            _add_validation_errors(form, error)
            return self.form_invalid(form)
        messages.success(self.request, "La opción se actualizó correctamente.")
        return super().form_valid(form)


class VariableOptionDeleteView(
    ResearcherRequiredMixin,
    DraftExperimentConfigurationMixin,
    OwnedExperimentConfigurationMixin,
    View,
):
    """Delete an option exclusively through POST."""

    http_method_names = ["post"]
    configuration_error_message = (
        "Las opciones no pueden modificarse después de publicar el "
        "experimento."
    )

    def post(self, request, *args, **kwargs):
        delete_variable_option(option=self.get_option(), actor=request.user)
        messages.success(request, "La opción se eliminó correctamente.")
        return redirect(
            "experiments:variables",
            experiment_pk=self.get_experiment().pk,
        )


class ExperimentListView(
    ResearcherRequiredMixin,
    LenientPaginationMixin,
    ListView,
):
    """List only the experiments owned by the authenticated researcher."""

    model = Experiment
    template_name = "experiments/experiment_list.html"
    context_object_name = "experiments"
    paginate_by = EXPERIMENTS_PAGE_SIZE

    def get_queryset(self):
        return (
            Experiment.objects.filter(researcher=self.request.user)
            .exclude(status=ExperimentStatus.ARCHIVED)
            .annotate(participant_count=Count("participations"))
            .order_by("-created_at", "-pk")
        )


class ArchivedExperimentListView(
    ResearcherRequiredMixin,
    LenientPaginationMixin,
    ListView,
):
    """List only archived experiments owned by the researcher."""

    model = Experiment
    template_name = "experiments/experiment_archived_list.html"
    context_object_name = "experiments"
    paginate_by = ARCHIVED_EXPERIMENTS_PAGE_SIZE

    def get_queryset(self):
        return (
            Experiment.objects.filter(
                researcher=self.request.user,
                status=ExperimentStatus.ARCHIVED,
            )
            .annotate(participant_count=Count("participations"))
            .order_by("-updated_at", "-pk")
        )


class ExperimentCreateView(ResearcherRequiredMixin, FormView):
    """Create a draft experiment owned by the authenticated user."""

    template_name = "experiments/experiment_form.html"
    form_class = ExperimentForm
    success_url = reverse_lazy("experiments:list")

    def get_context_data(self, **kwargs):
        context = super().get_context_data(**kwargs)
        context.update(
            {
                "page_title": "Crear experimento",
                "intro_text": (
                    "Definí los datos básicos y la cantidad de intentos de "
                    "la prueba. El experimento se guardará inicialmente "
                    "como borrador."
                ),
                "submit_label": "Crear experimento",
            }
        )
        return context

    def form_valid(self, form):
        self.experiment = create_experiment(
            researcher=self.request.user,
            **form.cleaned_data,
        )
        messages.success(
            self.request,
            "El experimento se creó correctamente.",
        )
        return super().form_valid(form)


class ExperimentUpdateView(ResearcherRequiredMixin, FormView):
    """Edit an experiment selected only from the researcher's queryset."""

    template_name = "experiments/experiment_form.html"
    success_url = reverse_lazy("experiments:list")

    def get_queryset(self):
        return Experiment.objects.filter(researcher=self.request.user)

    def get_object(self):
        if not hasattr(self, "experiment"):
            self.experiment = get_object_or_404(
                self.get_queryset(),
                pk=self.kwargs["pk"],
            )
        return self.experiment

    def get_form_kwargs(self):
        kwargs = super().get_form_kwargs()
        kwargs["instance"] = self.get_object()
        return kwargs

    def get_form_class(self):
        status = self.get_object().status
        if status == ExperimentStatus.DRAFT:
            return ExperimentForm
        if status == ExperimentStatus.ACTIVE:
            return PublishedExperimentOperationalForm
        raise PermissionDenied(
            "Los experimentos finalizados no pueden modificarse."
        )

    def get_context_data(self, **kwargs):
        context = super().get_context_data(**kwargs)
        experiment = self.get_object()
        if experiment.status == ExperimentStatus.DRAFT:
            intro_text = (
                "Podés modificar la configuración mientras el experimento "
                "permanezca en borrador."
            )
        else:
            intro_text = (
                "La configuración metodológica quedó bloqueada al publicar "
                "el experimento. Podés ampliar la fecha de cierre, aumentar "
                "el límite de participantes y elegir qué resultados verá "
                "cada participante."
            )
        context.update(
            {
                "experiment": experiment,
                "page_title": "Editar experimento",
                "intro_text": intro_text,
                "submit_label": "Guardar cambios",
            }
        )
        return context

    def form_valid(self, form):
        experiment = self.get_object()
        try:
            if experiment.status == ExperimentStatus.DRAFT:
                self.experiment = update_experiment(
                    experiment=experiment,
                    actor=self.request.user,
                    **form.cleaned_data,
                )
            elif experiment.status == ExperimentStatus.ACTIVE:
                self.experiment = update_published_experiment_operations(
                    experiment=experiment,
                    actor=self.request.user,
                    **form.cleaned_data,
                )
            else:
                raise PermissionDenied(
                    "Los experimentos finalizados no pueden modificarse."
                )
        except ValidationError as error:
            self._add_validation_errors(form, error)
            return self.form_invalid(form)

        messages.success(
            self.request,
            "El experimento se actualizó correctamente.",
        )
        return super().form_valid(form)

    @staticmethod
    def _add_validation_errors(form, error):
        if hasattr(error, "message_dict"):
            for field_name, field_errors in error.message_dict.items():
                target = field_name if field_name in form.fields else None
                for field_error in field_errors:
                    form.add_error(target, field_error)
            return
        for field_error in error.messages:
            form.add_error(None, field_error)


class ExperimentPublishView(ResearcherRequiredMixin, View):
    """Publish an owned draft through the experiment lifecycle service."""

    http_method_names = ["post"]

    def post(self, request, pk):
        experiment = get_object_or_404(
            Experiment.objects.filter(researcher=request.user),
            pk=pk,
        )
        try:
            publish_experiment(
                experiment=experiment,
                actor=request.user,
            )
        except ValidationError as error:
            messages.error(
                request,
                "No se pudo publicar el experimento: "
                f"{self._validation_message(error)}",
            )
            return redirect("experiments:edit", pk=experiment.pk)

        messages.success(
            request,
            "El experimento se publicó correctamente.",
        )
        return redirect("experiments:list")

    @staticmethod
    def _validation_message(error):
        if hasattr(error, "message_dict"):
            return " ".join(
                message
                for messages_for_field in error.message_dict.values()
                for message in messages_for_field
            )
        return " ".join(error.messages)


class ExperimentFinishView(ResearcherRequiredMixin, View):
    """Finish an owned active experiment through an explicit POST action."""

    http_method_names = ["post"]

    def post(self, request, pk):
        experiment = get_object_or_404(
            Experiment.objects.filter(researcher=request.user),
            pk=pk,
        )
        try:
            finish_experiment(
                experiment=experiment,
                actor=request.user,
            )
        except ValidationError:
            messages.error(
                request,
                "El experimento ya no puede finalizarse.",
            )
            return redirect("experiments:list")

        messages.success(
            request,
            "El experimento fue finalizado correctamente.",
        )
        return redirect("experiments:list")


class ExperimentConsolidateView(ResearcherRequiredMixin, View):
    """Consolidate an owned finished experiment through POST."""

    http_method_names = ["post"]

    def post(self, request, pk):
        experiment = get_object_or_404(
            Experiment.objects.filter(researcher=request.user), pk=pk
        )
        try:
            consolidate_experiment(experiment=experiment, actor=request.user)
        except ValidationError as error:
            messages.error(request, " ".join(error.messages))
        else:
            messages.success(request, "El experimento fue consolidado correctamente.")
        return redirect("experiments:list")


class ExperimentArchiveView(ResearcherRequiredMixin, View):
    """Logically archive an owned consolidated experiment through POST."""

    http_method_names = ["post"]

    def post(self, request, pk):
        experiment = get_object_or_404(
            Experiment.objects.filter(researcher=request.user), pk=pk
        )
        try:
            archive_experiment(experiment=experiment, actor=request.user)
        except ValidationError as error:
            messages.error(request, " ".join(error.messages))
            return redirect("experiments:list")
        messages.success(request, "El experimento fue archivado correctamente.")
        return redirect("experiments:archived")


class ExperimentUnarchiveView(ResearcherRequiredMixin, View):
    """Return an owned archived experiment to the consolidated list."""

    http_method_names = ["post"]

    def post(self, request, pk):
        experiment = get_object_or_404(
            Experiment.objects.filter(researcher=request.user),
            pk=pk,
        )
        try:
            unarchive_experiment(experiment=experiment, actor=request.user)
        except ValidationError as error:
            messages.error(request, " ".join(error.messages))
            return redirect("experiments:archived")
        messages.success(
            request,
            "El experimento fue desarchivado correctamente.",
        )
        return redirect("experiments:list")


class ExperimentResultsView(ResearcherRequiredMixin, TemplateView):
    """Show read-only results for an owned active or finished experiment."""

    template_name = "experiments/experiment_results.html"

    def get_experiment(self):
        if not hasattr(self, "experiment"):
            self.experiment = get_object_or_404(
                Experiment.objects.filter(researcher=self.request.user),
                pk=self.kwargs["pk"],
            )
        return self.experiment

    def get(self, request, *args, **kwargs):
        experiment = self.get_experiment()
        if experiment.status not in (
            ExperimentStatus.ACTIVE,
            ExperimentStatus.FINISHED,
            ExperimentStatus.CONSOLIDATED,
            ExperimentStatus.ARCHIVED,
        ):
            raise PermissionDenied(
                "Los resultados no están disponibles para este experimento."
            )
        return super().get(request, *args, **kwargs)

    def get_context_data(self, **kwargs):
        context = super().get_context_data(**kwargs)
        experiment = self.get_experiment()
        participation_paginator = Paginator(
            get_experiment_participation_rows(experiment),
            RESULTS_PARTICIPATIONS_PAGE_SIZE,
        )
        participation_page = get_page(
            participation_paginator,
            self.request.GET.get("page"),
        )
        participation_rows = _build_paginated_participation_rows(
            participation_page.object_list
        )
        participation_page.object_list = participation_rows
        context.update(
            {
                "experiment": experiment,
                "results_title": {
                    ExperimentStatus.ACTIVE: "Resultados parciales",
                    ExperimentStatus.FINISHED: "Resultados finales",
                    ExperimentStatus.CONSOLIDATED: "Resultados consolidados",
                    ExperimentStatus.ARCHIVED: "Resultados históricos",
                }[experiment.status],
                "can_review_inclusion": experiment.status in (
                    ExperimentStatus.ACTIVE,
                    ExperimentStatus.FINISHED,
                ),
                "variable_relationships": (
                    build_variable_relationship_analysis(experiment)
                ),
                **build_experiment_results(
                    experiment,
                    include_participation_rows=False,
                ),
                "participation_rows": participation_rows,
                "page_obj": participation_page,
                "paginator": participation_paginator,
                "is_paginated": participation_page.has_other_pages(),
                "pagination_page_range": get_elided_page_range(
                    participation_page
                ),
            }
        )
        return context


class ParticipationAnalysisInclusionView(ResearcherRequiredMixin, View):
    """Change analysis inclusion for an owned completed participation."""

    http_method_names = ["post"]
    included = None

    def post(self, request, experiment_pk, participation_pk):
        experiment = get_object_or_404(
            Experiment.objects.filter(researcher=request.user),
            pk=experiment_pk,
        )
        participation = get_object_or_404(
            Participation.objects.filter(experiment=experiment),
            pk=participation_pk,
        )
        service = (
            include_participation_in_analysis
            if self.included
            else exclude_participation_from_analysis
        )
        try:
            service(
                experiment=experiment,
                participation=participation,
                actor=request.user,
            )
        except ValidationError:
            messages.error(
                request,
                "No fue posible modificar la inclusión de la participación.",
            )
        else:
            messages.success(
                request,
                (
                    "La participación fue reincorporada al análisis."
                    if self.included
                    else "La participación fue excluida del análisis."
                ),
            )
        results_url = reverse("experiments:results", args=[experiment.pk])
        page = request.POST.get("page", "")
        if page.isdigit() and int(page) > 0:
            results_url = f"{results_url}?page={int(page)}"
        return redirect(results_url)


class ParticipationAnalysisExcludeView(ParticipationAnalysisInclusionView):
    """Exclude a participation from aggregate experiment metrics."""

    included = False


class ParticipationAnalysisIncludeView(ParticipationAnalysisInclusionView):
    """Reinclude a participation in aggregate experiment metrics."""

    included = True
