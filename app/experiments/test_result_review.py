"""Tests for participation inclusion review from experiment results."""

from datetime import timedelta

from django.contrib.auth import get_user_model
from django.test import TestCase
from django.urls import reverse
from django.utils import timezone

from analysis.services import calculate_analysis_result
from audit.models import AuditEvent
from core.choices import ExperimentStatus, ParticipationStatus
from participations.models import Participation
from participations.services import MANUAL_EXCLUSION_REASON
from reaction_test.models import AttemptPhase, ReactionAttempt

from .models import Experiment


class ParticipationAnalysisReviewViewTests(TestCase):
    """Verify secure POST actions and immediate metric recalculation."""

    @classmethod
    def setUpTestData(cls):
        user_model = get_user_model()
        cls.owner = user_model.objects.create_user(
            email="review-view-owner@example.com",
            password="a-secure-test-password",
            first_name="Review",
            last_name="Owner",
        )
        cls.other = user_model.objects.create_user(
            email="review-view-other@example.com",
            password="a-secure-test-password",
            first_name="Other",
            last_name="Researcher",
        )
        cls.admin = user_model.objects.create_superuser(
            email="review-view-admin@example.com",
            password="a-secure-test-password",
            first_name="Review",
            last_name="Admin",
        )

    def setUp(self):
        self.experiment = self.create_experiment(
            self.owner,
            ExperimentStatus.ACTIVE,
            "Review view experiment",
        )
        self.other_experiment = self.create_experiment(
            self.owner,
            ExperimentStatus.ACTIVE,
            "Other review view experiment",
        )
        self.participation_a = self.create_completed(self.experiment)
        self.participation_b = self.create_completed(self.experiment)
        self.create_attempt(self.participation_a, 200, correct=True)
        self.create_attempt(self.participation_b, 400, correct=False)
        calculate_analysis_result(self.participation_a)
        calculate_analysis_result(self.participation_b)

    @staticmethod
    def create_experiment(researcher, status, name):
        return Experiment.objects.create(
            researcher=researcher,
            name=name,
            status=status,
            activation_date=timezone.now() - timedelta(days=1),
            practice_attempts=1,
            official_attempts=2,
            min_wait_time_ms=1000,
            max_wait_time_ms=3000,
        )

    @staticmethod
    def create_completed(experiment):
        now = timezone.now()
        return Participation.objects.create(
            experiment=experiment,
            start_time=now - timedelta(minutes=1),
            end_time=now,
            status=ParticipationStatus.COMPLETED,
            included=True,
        )

    @staticmethod
    def create_attempt(participation, milliseconds, *, correct):
        started_at = timezone.now()
        return ReactionAttempt.objects.create(
            participation=participation,
            stimulus_number=1,
            expected_response="LEFT",
            participant_response="LEFT" if correct else "RIGHT",
            reaction_time_ms=milliseconds,
            correct=correct,
            started_at=started_at,
            responded_at=started_at + timedelta(milliseconds=milliseconds),
            phase=AttemptPhase.OFFICIAL,
            is_valid=True,
        )

    def results_url(self, experiment=None):
        return reverse(
            "experiments:results",
            args=[(experiment or self.experiment).pk],
        )

    def action_url(self, action, participation=None, experiment=None):
        return reverse(
            f"experiments:{action}_participation",
            args=[
                (experiment or self.experiment).pk,
                (participation or self.participation_b).pk,
            ],
        )

    def test_exclude_and_reinclude_recalculate_metrics_immediately(self):
        self.client.force_login(self.owner)
        initial = self.client.get(self.results_url()).context
        self.assertEqual(initial["summary"]["included_participations"], 2)
        self.assertEqual(initial["metrics"]["mean_reaction_time_ms"], 300)
        self.assertEqual(initial["metrics"]["median_reaction_time_ms"], 300)
        self.assertAlmostEqual(
            initial["metrics"]["standard_deviation_ms"],
            141.421356,
            places=5,
        )
        self.assertEqual(initial["metrics"]["correct_attempts"], 1)
        self.assertEqual(initial["metrics"]["incorrect_attempts"], 1)
        self.assertEqual(initial["metrics"]["accuracy_percentage"], 50)

        excluded = self.client.post(
            self.action_url("exclude"),
            follow=True,
        )

        self.assertRedirects(excluded, self.results_url())
        self.participation_b.refresh_from_db()
        self.assertFalse(self.participation_b.included)
        self.assertEqual(
            self.participation_b.exclusion_reason,
            MANUAL_EXCLUSION_REASON,
        )
        self.assertEqual(excluded.context["summary"]["included_participations"], 1)
        self.assertEqual(excluded.context["metrics"]["valid_attempts"], 1)
        self.assertEqual(excluded.context["metrics"]["correct_attempts"], 1)
        self.assertEqual(excluded.context["metrics"]["incorrect_attempts"], 0)
        self.assertEqual(excluded.context["metrics"]["accuracy_percentage"], 100)
        self.assertEqual(excluded.context["metrics"]["mean_reaction_time_ms"], 200)
        self.assertEqual(excluded.context["metrics"]["median_reaction_time_ms"], 200)
        self.assertEqual(excluded.context["metrics"]["standard_deviation_ms"], 0)
        self.assertContains(excluded, "Excluida")

        reincluded = self.client.post(
            self.action_url("include"),
            follow=True,
        )

        self.participation_b.refresh_from_db()
        self.assertTrue(self.participation_b.included)
        self.assertIsNone(self.participation_b.exclusion_reason)
        self.assertEqual(reincluded.context["summary"]["included_participations"], 2)
        self.assertEqual(reincluded.context["metrics"]["mean_reaction_time_ms"], 300)
        self.assertEqual(AuditEvent.objects.count(), 2)

    def test_anonymous_admin_and_other_researcher_access(self):
        url = self.action_url("exclude")
        self.assertRedirects(
            self.client.post(url),
            f"{reverse('accounts:login')}?next={url}",
        )
        self.client.force_login(self.admin)
        self.assertEqual(self.client.post(url).status_code, 403)
        self.client.force_login(self.other)
        self.assertEqual(self.client.post(url).status_code, 404)
        self.participation_b.refresh_from_db()
        self.assertTrue(self.participation_b.included)
        self.assertFalse(AuditEvent.objects.exists())

    def test_get_is_not_allowed_and_does_not_modify(self):
        self.client.force_login(self.owner)

        self.assertEqual(
            self.client.get(self.action_url("exclude")).status_code,
            405,
        )
        self.participation_b.refresh_from_db()
        self.assertTrue(self.participation_b.included)
        self.assertFalse(AuditEvent.objects.exists())

    def test_cross_experiment_participation_id_returns_404(self):
        foreign = self.create_completed(self.other_experiment)
        self.client.force_login(self.owner)

        response = self.client.post(
            self.action_url("exclude", participation=foreign)
        )

        self.assertEqual(response.status_code, 404)
        foreign.refresh_from_db()
        self.assertTrue(foreign.included)
        self.assertFalse(AuditEvent.objects.exists())

    def test_incomplete_and_duplicate_operations_do_not_audit(self):
        incomplete = Participation.objects.create(experiment=self.experiment)
        self.client.force_login(self.owner)

        invalid = self.client.post(
            self.action_url("exclude", participation=incomplete),
            follow=True,
        )
        duplicate = self.client.post(
            self.action_url("include", participation=self.participation_a),
            follow=True,
        )

        self.assertContains(
            invalid,
            "No fue posible modificar la inclusión de la participación.",
        )
        self.assertEqual(duplicate.status_code, 200)
        incomplete.refresh_from_db()
        self.assertFalse(incomplete.included)
        self.assertFalse(AuditEvent.objects.exists())

    def test_active_finished_and_historical_result_policies(self):
        self.client.force_login(self.owner)
        self.assertContains(
            self.client.get(self.results_url()),
            "Resultados parciales",
        )

        for status, title in (
            (ExperimentStatus.FINISHED, "Resultados finales"),
            (ExperimentStatus.CONSOLIDATED, "Resultados consolidados"),
            (ExperimentStatus.ARCHIVED, "Resultados hist\u00f3ricos"),
        ):
            with self.subTest(status=status):
                Experiment.objects.filter(pk=self.experiment.pk).update(
                    status=status
                )
                response = self.client.get(self.results_url())
                self.assertEqual(response.status_code, 200)
                self.assertContains(response, title)
                if status == ExperimentStatus.FINISHED:
                    self.assertContains(response, "Excluir")
                else:
                    self.assertNotContains(response, "Excluir")
                    self.assertNotContains(response, "Reincorporar")

    def test_confirmation_hooks_and_configuration_stays_fixed(self):
        original_configuration = (
            self.experiment.name,
            self.experiment.status,
            self.experiment.practice_attempts,
            self.experiment.official_attempts,
        )
        self.client.force_login(self.owner)

        response = self.client.get(self.results_url())
        self.assertContains(response, "data-confirm-download", count=3)
        self.assertContains(response, "data-confirm-submit", count=2)
        self.assertNotContains(response, 'name="exclusion_reason"')
        self.assertNotContains(response, "textarea")
        self.client.post(self.action_url("exclude"))
        self.experiment.refresh_from_db()

        self.assertEqual(
            original_configuration,
            (
                self.experiment.name,
                self.experiment.status,
                self.experiment.practice_attempts,
                self.experiment.official_attempts,
            ),
        )

    def test_dashboard_links_historical_results_but_not_draft(self):
        consolidated = self.create_experiment(
            self.owner,
            ExperimentStatus.CONSOLIDATED,
            "Consolidated results",
        )
        archived = self.create_experiment(
            self.owner,
            ExperimentStatus.ARCHIVED,
            "Archived results",
        )
        draft = Experiment.objects.create(
            researcher=self.owner,
            name="Draft without results",
            practice_attempts=0,
            official_attempts=1,
            min_wait_time_ms=1000,
            max_wait_time_ms=3000,
        )
        self.client.force_login(self.owner)

        response = self.client.get(reverse("experiments:list"))
        archived_response = self.client.get(reverse("experiments:archived"))

        for experiment in (
            self.experiment,
            consolidated,
        ):
            self.assertContains(
                response,
                f'href="{self.results_url(experiment)}"',
                html=False,
            )
        self.assertNotContains(response, archived.name)
        self.assertContains(
            archived_response,
            f'href="{self.results_url(archived)}"',
            html=False,
        )
        self.assertNotContains(
            response,
            f'href="{self.results_url(draft)}"',
            html=False,
        )
