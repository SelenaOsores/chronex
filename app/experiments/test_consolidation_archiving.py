"""Lifecycle coverage for consolidation and logical archiving."""

from datetime import timedelta

from django.contrib.auth import get_user_model
from django.core.exceptions import ValidationError
from django.test import TestCase
from django.urls import reverse
from django.utils import timezone

from analysis.models import AnalysisResult
from audit.models import AuditEvent
from core.choices import ExperimentStatus, ParticipationStatus, UserRole
from participations.models import Participation
from reaction_test.models import AttemptPhase, ReactionAttempt

from .models import Experiment
from .services import archive_experiment, consolidate_experiment


class ConsolidationArchivingTests(TestCase):
    @classmethod
    def setUpTestData(cls):
        user_model = get_user_model()
        cls.owner = user_model.objects.create_user(
            email="lifecycle-owner@example.com",
            password="a-secure-test-password",
            first_name="Lifecycle",
            last_name="Owner",
        )
        cls.other = user_model.objects.create_user(
            email="lifecycle-other@example.com",
            password="a-secure-test-password",
            first_name="Other",
            last_name="Researcher",
        )
        cls.admin = user_model.objects.create_user(
            email="lifecycle-admin@example.com",
            password="a-secure-test-password",
            first_name="Admin",
            last_name="User",
            role=UserRole.ADMIN,
        )

    def create_experiment(self, status=ExperimentStatus.FINISHED, **overrides):
        values = {
            "researcher": self.owner,
            "name": f"Lifecycle {status}",
            "description": "Lifecycle validation.",
            "status": status,
            "practice_attempts": 1,
            "official_attempts": 3,
            "min_wait_time_ms": 1000,
            "max_wait_time_ms": 2000,
        }
        values.update(overrides)
        return Experiment.objects.create(**values)

    def test_finished_experiment_consolidates_without_changing_data(self):
        experiment = self.create_experiment(participant_limit=20)
        now = timezone.now()
        participation = Participation.objects.create(
            experiment=experiment,
            status=ParticipationStatus.COMPLETED,
            start_time=now,
            end_time=now,
            included=True,
        )

        consolidated = consolidate_experiment(experiment=experiment, actor=self.owner)

        self.assertEqual(consolidated.status, ExperimentStatus.CONSOLIDATED)
        self.assertIsNotNone(consolidated.consolidation_date)
        self.assertEqual(consolidated.participant_limit, 20)
        participation.refresh_from_db()
        self.assertTrue(participation.included)
        event = AuditEvent.objects.get(experiment=experiment)
        self.assertEqual(event.metadata["from_status"], ExperimentStatus.FINISHED)
        self.assertEqual(event.metadata["to_status"], ExperimentStatus.CONSOLIDATED)

    def test_historical_closing_date_survives_consolidation_and_archiving(self):
        historical_closing_date = timezone.now() - timedelta(days=1)
        completion_date = timezone.now() - timedelta(days=2)
        experiment = self.create_experiment(
            closing_date=timezone.now() + timedelta(days=1),
            completion_date=completion_date,
        )
        Experiment.objects.filter(pk=experiment.pk).update(
            closing_date=historical_closing_date,
        )
        experiment.refresh_from_db()

        consolidated = consolidate_experiment(
            experiment=experiment,
            actor=self.owner,
        )
        self.assertEqual(consolidated.completion_date, completion_date)
        archived = archive_experiment(
            experiment=consolidated,
            actor=self.owner,
        )

        self.assertEqual(archived.status, ExperimentStatus.ARCHIVED)
        self.assertEqual(archived.closing_date, historical_closing_date)
        self.assertEqual(archived.completion_date, completion_date)

    def test_incomplete_participation_blocks_consolidation_without_audit(self):
        experiment = self.create_experiment()
        participation = Participation.objects.create(experiment=experiment)

        with self.assertRaisesMessage(
            ValidationError,
            "No se puede consolidar el experimento mientras existan participaciones incompletas.",
        ):
            consolidate_experiment(experiment=experiment, actor=self.owner)

        experiment.refresh_from_db()
        participation.refresh_from_db()
        self.assertEqual(experiment.status, ExperimentStatus.FINISHED)
        self.assertEqual(participation.status, ParticipationStatus.INCOMPLETE)
        self.assertFalse(AuditEvent.objects.exists())

    def test_only_finished_can_consolidate_and_only_consolidated_can_archive(self):
        for status in ExperimentStatus.values:
            experiment = self.create_experiment(status=status, name=f"Consolidate {status}")
            if status == ExperimentStatus.FINISHED:
                consolidate_experiment(experiment=experiment, actor=self.owner)
                continue
            with self.subTest(operation="consolidate", status=status):
                with self.assertRaises(ValidationError):
                    consolidate_experiment(experiment=experiment, actor=self.owner)

        for status in ExperimentStatus.values:
            experiment = self.create_experiment(status=status, name=f"Archive {status}")
            if status == ExperimentStatus.CONSOLIDATED:
                archive_experiment(experiment=experiment, actor=self.owner)
                continue
            with self.subTest(operation="archive", status=status):
                with self.assertRaises(ValidationError):
                    archive_experiment(experiment=experiment, actor=self.owner)

    def test_archiving_is_logical_and_preserves_related_history(self):
        experiment = self.create_experiment(status=ExperimentStatus.CONSOLIDATED)
        now = timezone.now()
        participation = Participation.objects.create(
            experiment=experiment,
            start_time=now - timedelta(seconds=1),
            status=ParticipationStatus.COMPLETED,
            end_time=now,
            included=True,
        )
        attempt = ReactionAttempt.objects.create(
            participation=participation,
            stimulus_number=1,
            expected_response="LEFT",
            participant_response="LEFT",
            reaction_time_ms=250,
            correct=True,
            started_at=now - timedelta(milliseconds=250),
            responded_at=now,
            phase=AttemptPhase.OFFICIAL,
            is_valid=True,
        )
        analysis = AnalysisResult.objects.create(
            participation=participation,
            total_attempts=1,
            valid_attempts=1,
            correct_attempts=1,
            incorrect_attempts=0,
            mean_reaction_time_ms=250,
            median_reaction_time_ms=250,
            standard_deviation_ms=0,
            minimum_reaction_time_ms=250,
            maximum_reaction_time_ms=250,
        )
        prior_event = AuditEvent.objects.create(
            action="EXPERIMENT_STATUS_CHANGED",
            experiment=experiment,
        )

        archived = archive_experiment(experiment=experiment, actor=self.owner)

        self.assertEqual(archived.status, ExperimentStatus.ARCHIVED)
        self.assertTrue(Experiment.objects.filter(pk=experiment.pk).exists())
        self.assertTrue(Participation.objects.filter(pk=participation.pk).exists())
        self.assertTrue(ReactionAttempt.objects.filter(pk=attempt.pk).exists())
        self.assertTrue(AnalysisResult.objects.filter(pk=analysis.pk).exists())
        self.assertTrue(AuditEvent.objects.filter(pk=prior_event.pk).exists())

    def test_transition_endpoints_enforce_method_role_and_ownership(self):
        experiment = self.create_experiment()
        consolidate_url = reverse("experiments:consolidate", args=[experiment.pk])
        self.assertEqual(self.client.get(consolidate_url).status_code, 302)

        self.client.force_login(self.owner)
        self.assertEqual(self.client.get(consolidate_url).status_code, 405)

        self.client.force_login(self.admin)
        self.assertEqual(self.client.post(consolidate_url).status_code, 403)

        self.client.force_login(self.other)
        self.assertEqual(self.client.post(consolidate_url).status_code, 404)

        self.client.force_login(self.owner)
        response = self.client.post(consolidate_url)
        self.assertRedirects(response, reverse("experiments:list"))
        experiment.refresh_from_db()
        self.assertEqual(experiment.status, ExperimentStatus.CONSOLIDATED)

        archive_url = reverse("experiments:archive", args=[experiment.pk])
        self.assertEqual(self.client.get(archive_url).status_code, 405)
        response = self.client.post(archive_url)
        self.assertRedirects(response, reverse("experiments:archived"))

    def test_dashboard_and_archive_history_are_separated_by_owner(self):
        operational = self.create_experiment(name="Operational visible")
        archived = self.create_experiment(
            status=ExperimentStatus.ARCHIVED,
            name="Archived visible",
        )
        foreign_archived = Experiment.objects.create(
            researcher=self.other,
            name="Foreign archived",
            description="Must stay private.",
            status=ExperimentStatus.ARCHIVED,
            official_attempts=1,
            min_wait_time_ms=1000,
            max_wait_time_ms=2000,
        )
        self.client.force_login(self.owner)

        dashboard = self.client.get(reverse("experiments:list"))
        history = self.client.get(reverse("experiments:archived"))

        self.assertContains(dashboard, operational.name)
        self.assertNotContains(dashboard, archived.name)
        self.assertContains(dashboard, "Ver archivados")
        self.assertContains(history, archived.name)
        self.assertNotContains(history, operational.name)
        self.assertNotContains(history, foreign_archived.name)

        self.client.force_login(self.admin)
        self.assertEqual(self.client.get(reverse("experiments:archived")).status_code, 403)

    def test_result_titles_and_review_actions_follow_status(self):
        self.client.force_login(self.owner)
        for status, title in (
            (ExperimentStatus.ACTIVE, "Resultados parciales"),
            (ExperimentStatus.FINISHED, "Resultados finales"),
            (ExperimentStatus.CONSOLIDATED, "Resultados consolidados"),
            (ExperimentStatus.ARCHIVED, "Resultados históricos"),
        ):
            experiment = self.create_experiment(status=status, name=f"Results {status}")
            response = self.client.get(reverse("experiments:results", args=[experiment.pk]))
            self.assertEqual(response.status_code, 200)
            self.assertContains(response, title)
            if status in (ExperimentStatus.CONSOLIDATED, ExperimentStatus.ARCHIVED):
                self.assertNotContains(response, "Excluir del análisis")
                self.assertNotContains(response, "Reincorporar al análisis")
