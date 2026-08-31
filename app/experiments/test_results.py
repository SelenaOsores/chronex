"""Tests for the researcher's read-only experiment results screen."""

from datetime import timedelta

from django.contrib.auth import get_user_model
from django.test import TestCase
from django.urls import reverse
from django.utils import timezone

from analysis.models import AnalysisResult
from analysis.services import calculate_analysis_result
from audit.models import AuditEvent
from core.choices import ExperimentStatus, ParticipationStatus
from participations.models import Participation
from reaction_test.models import AttemptPhase, ReactionAttempt

from .models import Experiment


class ExperimentResultsViewTests(TestCase):
    """Verify access, scientific filtering, rendering, and navigation."""

    @classmethod
    def setUpTestData(cls):
        user_model = get_user_model()
        cls.owner = user_model.objects.create_user(
            email="results-owner@example.com",
            password="a-secure-test-password",
            first_name="Results",
            last_name="Owner",
        )
        cls.other_researcher = user_model.objects.create_user(
            email="results-other@example.com",
            password="a-secure-test-password",
            first_name="Other",
            last_name="Researcher",
        )
        cls.admin = user_model.objects.create_superuser(
            email="results-admin@example.com",
            password="a-secure-test-password",
            first_name="Results",
            last_name="Admin",
        )
        cls.draft = cls.create_experiment(
            cls.owner,
            "Draft results",
            ExperimentStatus.DRAFT,
        )
        cls.active = cls.create_experiment(
            cls.owner,
            "Active results",
            ExperimentStatus.ACTIVE,
        )
        cls.finished = cls.create_experiment(
            cls.owner,
            "Finished results",
            ExperimentStatus.FINISHED,
        )
        cls.other_experiment = cls.create_experiment(
            cls.other_researcher,
            "Private foreign results",
            ExperimentStatus.ACTIVE,
        )

    @classmethod
    def create_experiment(cls, researcher, name, status):
        return Experiment.objects.create(
            researcher=researcher,
            name=name,
            description="Experiment used by results view tests.",
            status=status,
            activation_date=(
                timezone.now() - timedelta(days=1)
                if status != ExperimentStatus.DRAFT
                else None
            ),
            practice_attempts=1,
            official_attempts=4,
            min_wait_time_ms=1000,
            max_wait_time_ms=3000,
        )

    def results_url(self, experiment=None):
        return reverse(
            "experiments:results",
            args=[(experiment or self.active).pk],
        )

    def create_participation(
        self,
        *,
        experiment=None,
        included=True,
        completed=True,
    ):
        now = timezone.now()
        return Participation.objects.create(
            experiment=experiment or self.active,
            start_time=now - timedelta(minutes=2),
            end_time=now if completed else None,
            status=(
                ParticipationStatus.COMPLETED
                if completed
                else ParticipationStatus.INCOMPLETE
            ),
            included=included if completed else False,
            exclusion_reason=(
                "Excluded from scientific analysis."
                if completed and not included
                else None
            ),
        )

    def create_attempt(
        self,
        participation,
        reaction_time_ms,
        *,
        correct=True,
        is_valid=True,
        phase=AttemptPhase.OFFICIAL,
    ):
        started_at = timezone.now()
        return ReactionAttempt.objects.create(
            participation=participation,
            stimulus_number=participation.reaction_attempts.count() + 1,
            expected_response="LEFT",
            participant_response="LEFT" if correct else "RIGHT",
            reaction_time_ms=reaction_time_ms,
            correct=correct,
            started_at=started_at,
            responded_at=started_at + timedelta(milliseconds=reaction_time_ms),
            phase=phase,
            is_valid=is_valid,
        )

    def test_anonymous_user_is_redirected_to_login(self):
        response = self.client.get(self.results_url())

        self.assertRedirects(
            response,
            f"{reverse('accounts:login')}?next={self.results_url()}",
        )

    def test_admin_receives_403(self):
        self.client.force_login(self.admin)

        self.assertEqual(self.client.get(self.results_url()).status_code, 403)

    def test_other_researcher_receives_404(self):
        self.client.force_login(self.other_researcher)

        self.assertEqual(self.client.get(self.results_url()).status_code, 404)

    def test_owner_can_view_active_and_finished_results(self):
        self.client.force_login(self.owner)

        for experiment in (self.active, self.finished):
            with self.subTest(status=experiment.status):
                response = self.client.get(self.results_url(experiment))
                self.assertEqual(response.status_code, 200)
                self.assertTemplateUsed(
                    response,
                    "experiments/experiment_results.html",
                )
                self.assertContains(response, experiment.name)

    def test_draft_does_not_expose_results(self):
        self.client.force_login(self.owner)

        self.assertEqual(
            self.client.get(self.results_url(self.draft)).status_code,
            403,
        )

    def test_summary_distinguishes_registered_completed_included_and_excluded(self):
        self.create_participation(included=True)
        self.create_participation(included=False)
        self.create_participation(completed=False)
        self.client.force_login(self.owner)

        response = self.client.get(self.results_url())

        self.assertEqual(
            response.context["summary"],
            {
                "total_participations": 3,
                "completed_participations": 2,
                "included_participations": 1,
                "excluded_participations": 1,
            },
        )

    def test_metrics_use_only_valid_official_attempts_from_included_participations(self):
        self.assertFalse(self.active.show_average)
        self.assertFalse(self.active.show_median)
        self.assertFalse(self.active.show_minimum)
        self.assertFalse(self.active.show_maximum)
        self.assertFalse(self.active.show_valid_attempts)
        self.assertFalse(self.active.show_invalid_attempts)
        included = self.create_participation(included=True)
        excluded = self.create_participation(included=False)
        self.create_attempt(included, 200, correct=True)
        self.create_attempt(included, 300, correct=False)
        self.create_attempt(
            included,
            900,
            correct=True,
            is_valid=False,
        )
        self.create_attempt(
            included,
            1000,
            phase=AttemptPhase.PRACTICE,
        )
        self.create_attempt(excluded, 800, correct=True)
        calculate_analysis_result(included)
        calculate_analysis_result(excluded)
        self.client.force_login(self.owner)

        metrics = self.client.get(self.results_url()).context["metrics"]

        self.assertEqual(metrics["valid_attempts"], 2)
        self.assertEqual(metrics["correct_attempts"], 1)
        self.assertEqual(metrics["incorrect_attempts"], 1)
        self.assertEqual(metrics["accuracy_percentage"], 50)
        self.assertEqual(metrics["mean_reaction_time_ms"], 250)
        self.assertEqual(metrics["median_reaction_time_ms"], 250)
        self.assertAlmostEqual(
            metrics["standard_deviation_ms"],
            70.710678,
            places=5,
        )

    def test_single_valid_attempt_uses_zero_standard_deviation(self):
        participation = self.create_participation()
        self.create_attempt(participation, 275)
        calculate_analysis_result(participation)
        self.client.force_login(self.owner)

        metrics = self.client.get(self.results_url()).context["metrics"]

        self.assertEqual(metrics["standard_deviation_ms"], 0)

    def test_zero_data_is_safe_and_renders_placeholders(self):
        self.client.force_login(self.owner)

        response = self.client.get(self.results_url())

        self.assertEqual(response.context["metrics"]["valid_attempts"], 0)
        self.assertIsNone(response.context["metrics"]["accuracy_percentage"])
        self.assertIsNone(response.context["metrics"]["mean_reaction_time_ms"])
        self.assertContains(
            response,
            "Todavía no hay datos suficientes para calcular resultados.",
        )
        self.assertNotContains(response, "None ms")
        self.assertNotContains(response, "NaN")

    def test_participation_table_reuses_individual_analysis(self):
        participation = self.create_participation()
        self.create_attempt(participation, 200, correct=True)
        self.create_attempt(participation, 400, correct=False)
        calculate_analysis_result(participation)
        self.client.force_login(self.owner)

        response = self.client.get(self.results_url())
        row = response.context["participation_rows"][0]

        self.assertEqual(row["participation"], participation)
        self.assertEqual(row["valid_attempts"], 2)
        self.assertEqual(row["accuracy_percentage"], 50)
        self.assertEqual(row["mean_reaction_time_ms"], 300)

    def test_results_never_include_another_experiment(self):
        own_participation = self.create_participation()
        foreign_participation = self.create_participation(
            experiment=self.other_experiment,
        )
        self.create_attempt(own_participation, 200)
        self.create_attempt(foreign_participation, 999)
        calculate_analysis_result(own_participation)
        calculate_analysis_result(foreign_participation)
        self.client.force_login(self.owner)

        response = self.client.get(self.results_url())

        row_ids = {
            row["participation"].pk
            for row in response.context["participation_rows"]
        }
        self.assertEqual(row_ids, {own_participation.pk})
        self.assertEqual(response.context["metrics"]["mean_reaction_time_ms"], 200)

    def test_dashboard_links_results_only_for_active_and_finished(self):
        self.client.force_login(self.owner)

        response = self.client.get(reverse("experiments:list"))

        self.assertContains(
            response,
            f'href="{self.results_url(self.active)}"',
            html=False,
        )
        self.assertContains(
            response,
            f'href="{self.results_url(self.finished)}"',
            html=False,
        )
        self.assertNotContains(
            response,
            f'href="{self.results_url(self.draft)}"',
            html=False,
        )

    def test_results_page_uses_existing_export_urls(self):
        self.client.force_login(self.owner)

        response = self.client.get(self.results_url())

        self.assertContains(
            response,
            reverse("exports:participations", args=[self.active.pk]),
        )
        self.assertContains(
            response,
            reverse("exports:official_attempts", args=[self.active.pk]),
        )
        self.assertContains(
            response,
            reverse("exports:analysis_results", args=[self.active.pk]),
        )
        self.assertContains(response, "data-confirm-download", count=3)
        self.assertContains(
            response,
            "¿Querés descargar el archivo de participaciones?",
        )

    def test_results_page_renders_variable_relationship_section(self):
        self.client.force_login(self.owner)

        response = self.client.get(self.results_url())

        self.assertContains(response, "Relación entre variables y resultados")
        self.assertContains(
            response,
            "Este experimento no tiene variables configuradas para analizar.",
        )

    def test_reading_results_does_not_modify_data_or_create_audit_events(self):
        participation = self.create_participation()
        self.create_attempt(participation, 240)
        result = calculate_analysis_result(participation)
        calculated_at = result.calculated_at
        counts_before = {
            "participations": Participation.objects.count(),
            "attempts": ReactionAttempt.objects.count(),
            "results": AnalysisResult.objects.count(),
        }
        AuditEvent.objects.all().delete()
        self.client.force_login(self.owner)

        response = self.client.get(self.results_url())

        self.assertEqual(response.status_code, 200)
        self.assertEqual(
            counts_before,
            {
                "participations": Participation.objects.count(),
                "attempts": ReactionAttempt.objects.count(),
                "results": AnalysisResult.objects.count(),
            },
        )
        result.refresh_from_db()
        self.assertEqual(result.calculated_at, calculated_at)
        self.assertFalse(AuditEvent.objects.exists())
