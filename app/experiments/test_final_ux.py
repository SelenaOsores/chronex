"""Tests for closing-date visibility, unarchiving, and creation defaults."""

from datetime import datetime, timedelta
from zoneinfo import ZoneInfo

from django.contrib.auth import get_user_model
from django.core.exceptions import PermissionDenied, ValidationError
from django.test import TestCase
from django.urls import reverse
from django.utils import timezone

from analysis.models import AnalysisResult
from audit.models import AuditAction, AuditEvent
from core.choices import ExperimentStatus, ParticipationStatus
from core.constants import (
    DEFAULT_MAX_WAIT_TIME_MS,
    DEFAULT_MIN_WAIT_TIME_MS,
)
from participations.models import Participation

from .forms import ExperimentForm
from .models import Experiment
from .services import unarchive_experiment


class ExperimentFormWaitDefaultsTests(TestCase):
    @classmethod
    def setUpTestData(cls):
        cls.researcher = get_user_model().objects.create_user(
            email="wait-defaults@example.com",
            password="a-secure-test-password",
            first_name="Wait",
            last_name="Defaults",
        )

    def valid_data(self, **overrides):
        data = {
            "name": "Default wait experiment",
            "description": "Validate suggested initial wait values.",
            "closing_date": "",
            "participant_limit": "",
            "practice_attempts": "1",
            "official_attempts": "5",
            "min_wait_time_ms": str(DEFAULT_MIN_WAIT_TIME_MS),
            "max_wait_time_ms": str(DEFAULT_MAX_WAIT_TIME_MS),
            "minimum_valid_reaction_time_ms": "100",
            "maximum_valid_reaction_time_ms": "1500",
        }
        data.update(overrides)
        return data

    def test_creation_form_uses_recommended_initial_values_and_help(self):
        form = ExperimentForm()

        self.assertEqual(
            form.fields["min_wait_time_ms"].initial,
            DEFAULT_MIN_WAIT_TIME_MS,
        )
        self.assertEqual(
            form.fields["max_wait_time_ms"].initial,
            DEFAULT_MAX_WAIT_TIME_MS,
        )
        self.assertIn("Valor sugerido: 1000 ms", form.fields["min_wait_time_ms"].help_text)
        self.assertIn("Rango orientativo: 500–2000 ms", form.fields["min_wait_time_ms"].help_text)
        self.assertIn("Valor sugerido: 3000 ms", form.fields["max_wait_time_ms"].help_text)
        self.assertIn("Rango orientativo: 1500–5000 ms", form.fields["max_wait_time_ms"].help_text)

    def test_creation_page_renders_defaults_and_general_recommendation(self):
        self.client.force_login(self.researcher)

        response = self.client.get(reverse("experiments:create"))

        self.assertContains(response, 'value="1000"', html=False)
        self.assertContains(response, 'value="3000"', html=False)
        self.assertContains(
            response,
            "Utilizar un intervalo variable ayuda a reducir la anticipación del estímulo.",
        )

    def test_posting_initial_values_persists_them(self):
        self.client.force_login(self.researcher)

        response = self.client.post(
            reverse("experiments:create"),
            self.valid_data(),
        )

        self.assertRedirects(response, reverse("experiments:list"))
        experiment = Experiment.objects.get(name="Default wait experiment")
        self.assertEqual(experiment.min_wait_time_ms, 1000)
        self.assertEqual(experiment.max_wait_time_ms, 3000)

    def test_editing_draft_preserves_persisted_non_default_values(self):
        experiment = Experiment.objects.create(
            researcher=self.researcher,
            name="Custom waits",
            description="Persist custom waits.",
            practice_attempts=1,
            official_attempts=5,
            min_wait_time_ms=1750,
            max_wait_time_ms=4250,
        )

        form = ExperimentForm(instance=experiment)

        self.assertEqual(form["min_wait_time_ms"].value(), 1750)
        self.assertEqual(form["max_wait_time_ms"].value(), 4250)

    def test_equal_reversed_and_negative_wait_values_are_invalid(self):
        cases = (
            ("1000", "1000"),
            ("3000", "1000"),
            ("-1", "3000"),
        )
        for minimum, maximum in cases:
            with self.subTest(minimum=minimum, maximum=maximum):
                form = ExperimentForm(
                    data=self.valid_data(
                        min_wait_time_ms=minimum,
                        max_wait_time_ms=maximum,
                    )
                )
                self.assertFalse(form.is_valid())


class ExperimentClosingDateVisibilityTests(TestCase):
    @classmethod
    def setUpTestData(cls):
        cls.researcher = get_user_model().objects.create_user(
            email="closing-visible@example.com",
            password="a-secure-test-password",
            first_name="Closing",
            last_name="Visible",
        )
        cls.local_closing_date = datetime(
            2026,
            9,
            14,
            8,
            15,
            tzinfo=ZoneInfo("America/Argentina/Buenos_Aires"),
        )
        cls.expected_date = "14/09/2026 08:15"
        for status in (
            ExperimentStatus.ACTIVE,
            ExperimentStatus.FINISHED,
            ExperimentStatus.CONSOLIDATED,
            ExperimentStatus.ARCHIVED,
        ):
            Experiment.objects.create(
                researcher=cls.researcher,
                name=f"Closing {status}",
                description="Closing date visibility.",
                status=status,
                activation_date=timezone.now() - timedelta(days=1),
                consolidation_date=(
                    timezone.now() if status in {
                        ExperimentStatus.CONSOLIDATED,
                        ExperimentStatus.ARCHIVED,
                    } else None
                ),
                closing_date=cls.local_closing_date,
                practice_attempts=1,
                official_attempts=5,
                min_wait_time_ms=1000,
                max_wait_time_ms=3000,
            )
        cls.without_date = Experiment.objects.create(
            researcher=cls.researcher,
            name="No closing date",
            description="No closing date configured.",
            practice_attempts=1,
            official_attempts=5,
            min_wait_time_ms=1000,
            max_wait_time_ms=3000,
        )

    def test_main_dashboard_always_shows_local_closing_date_or_absence(self):
        self.client.force_login(self.researcher)

        response = self.client.get(reverse("experiments:list"))

        self.assertContains(response, "Cierre:", count=3)
        self.assertContains(response, self.expected_date, count=3)
        self.assertContains(response, "Sin fecha de cierre")
        for status in (
            ExperimentStatus.ACTIVE,
            ExperimentStatus.FINISHED,
            ExperimentStatus.CONSOLIDATED,
        ):
            self.assertContains(response, f"Closing {status}")
        self.assertNotContains(response, "Closing ARCHIVED")

    def test_archived_list_preserves_local_historical_closing_date(self):
        self.client.force_login(self.researcher)

        response = self.client.get(reverse("experiments:archived"))

        self.assertContains(response, "Closing ARCHIVED")
        self.assertContains(response, "Cierre:")
        self.assertContains(response, self.expected_date)


class ExperimentUnarchiveServiceTests(TestCase):
    @classmethod
    def setUpTestData(cls):
        user_model = get_user_model()
        cls.owner = user_model.objects.create_user(
            email="unarchive-owner@example.com",
            password="a-secure-test-password",
            first_name="Unarchive",
            last_name="Owner",
        )
        cls.other = user_model.objects.create_user(
            email="unarchive-other@example.com",
            password="a-secure-test-password",
            first_name="Other",
            last_name="Researcher",
        )
        cls.admin = user_model.objects.create_superuser(
            email="unarchive-admin@example.com",
            password="a-secure-test-password",
            first_name="Unarchive",
            last_name="Admin",
        )

    def create_experiment(self, status=ExperimentStatus.ARCHIVED):
        now = timezone.now()
        return Experiment.objects.create(
            researcher=self.owner,
            name=f"Unarchive {status}",
            description="Unarchive lifecycle validation.",
            status=status,
            activation_date=now - timedelta(days=3),
            completion_date=now - timedelta(days=2),
            consolidation_date=now - timedelta(days=1),
            closing_date=now + timedelta(days=10),
            practice_attempts=1,
            official_attempts=5,
            min_wait_time_ms=1000,
            max_wait_time_ms=3000,
        )

    def test_unarchive_changes_only_status_and_audits_transition(self):
        experiment = self.create_experiment()
        consolidation_date = experiment.consolidation_date
        closing_date = experiment.closing_date
        activation_date = experiment.activation_date
        completion_date = experiment.completion_date
        updated_at = experiment.updated_at
        now = timezone.now()
        participation = Participation.objects.create(
            experiment=experiment,
            start_time=now - timedelta(minutes=1),
            end_time=now,
            status=ParticipationStatus.COMPLETED,
            included=True,
        )
        result = AnalysisResult.objects.create(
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

        unarchived = unarchive_experiment(
            experiment=experiment,
            actor=self.owner,
        )

        self.assertEqual(unarchived.status, ExperimentStatus.CONSOLIDATED)
        self.assertEqual(unarchived.consolidation_date, consolidation_date)
        self.assertEqual(unarchived.closing_date, closing_date)
        self.assertEqual(unarchived.activation_date, activation_date)
        self.assertEqual(unarchived.completion_date, completion_date)
        self.assertEqual(unarchived.updated_at, updated_at)
        self.assertTrue(Participation.objects.filter(pk=participation.pk).exists())
        self.assertTrue(AnalysisResult.objects.filter(pk=result.pk).exists())
        event = AuditEvent.objects.get()
        self.assertEqual(event.action, AuditAction.EXPERIMENT_STATUS_CHANGED)
        self.assertEqual(
            event.metadata,
            {
                "from_status": ExperimentStatus.ARCHIVED,
                "to_status": ExperimentStatus.CONSOLIDATED,
            },
        )

    def test_historical_past_closing_date_is_preserved(self):
        experiment = self.create_experiment()
        past_date = timezone.now() - timedelta(days=1)
        Experiment.objects.filter(pk=experiment.pk).update(
            closing_date=past_date
        )
        experiment.refresh_from_db()

        result = unarchive_experiment(experiment=experiment, actor=self.owner)

        self.assertEqual(result.closing_date, past_date)

    def test_only_archived_state_is_accepted_without_false_audit(self):
        for status in (
            ExperimentStatus.DRAFT,
            ExperimentStatus.ACTIVE,
            ExperimentStatus.FINISHED,
            ExperimentStatus.CONSOLIDATED,
        ):
            with self.subTest(status=status):
                experiment = self.create_experiment(status=status)
                with self.assertRaises(ValidationError):
                    unarchive_experiment(
                        experiment=experiment,
                        actor=self.owner,
                    )
                experiment.refresh_from_db()
                self.assertEqual(experiment.status, status)
        self.assertFalse(AuditEvent.objects.exists())

    def test_admin_and_other_researcher_are_rejected(self):
        for actor in (self.admin, self.other):
            experiment = self.create_experiment()
            with self.subTest(actor=actor.email):
                with self.assertRaises(PermissionDenied):
                    unarchive_experiment(experiment=experiment, actor=actor)
                experiment.refresh_from_db()
                self.assertEqual(experiment.status, ExperimentStatus.ARCHIVED)
        self.assertFalse(AuditEvent.objects.exists())


class ExperimentUnarchiveViewTests(TestCase):
    @classmethod
    def setUpTestData(cls):
        user_model = get_user_model()
        cls.owner = user_model.objects.create_user(
            email="unarchive-view-owner@example.com",
            password="a-secure-test-password",
            first_name="View",
            last_name="Owner",
        )
        cls.other = user_model.objects.create_user(
            email="unarchive-view-other@example.com",
            password="a-secure-test-password",
            first_name="Other",
            last_name="View",
        )
        cls.admin = user_model.objects.create_superuser(
            email="unarchive-view-admin@example.com",
            password="a-secure-test-password",
            first_name="Admin",
            last_name="View",
        )

    def setUp(self):
        now = timezone.now()
        self.experiment = Experiment.objects.create(
            researcher=self.owner,
            name="Archived view experiment",
            description="Archived experiment for view tests.",
            status=ExperimentStatus.ARCHIVED,
            activation_date=now - timedelta(days=3),
            completion_date=now - timedelta(days=2),
            consolidation_date=now - timedelta(days=1),
            closing_date=now + timedelta(days=10),
            practice_attempts=1,
            official_attempts=5,
            min_wait_time_ms=1000,
            max_wait_time_ms=3000,
        )

    def url(self):
        return reverse("experiments:unarchive", args=[self.experiment.pk])

    def test_anonymous_admin_foreign_and_get_access_rules(self):
        response = self.client.post(self.url())
        self.assertRedirects(
            response,
            f"{reverse('accounts:login')}?next={self.url()}",
        )

        self.client.force_login(self.admin)
        self.assertEqual(self.client.post(self.url()).status_code, 403)

        self.client.force_login(self.other)
        self.assertEqual(self.client.post(self.url()).status_code, 404)

        self.client.force_login(self.owner)
        self.assertEqual(self.client.get(self.url()).status_code, 405)
        self.experiment.refresh_from_db()
        self.assertEqual(self.experiment.status, ExperimentStatus.ARCHIVED)
        self.assertFalse(AuditEvent.objects.exists())

    def test_archived_page_has_post_confirmation_and_owner_can_unarchive(self):
        self.client.force_login(self.owner)
        archived = self.client.get(reverse("experiments:archived"))
        self.assertContains(archived, "Desarchivar")
        self.assertContains(archived, f'action="{self.url()}"', html=False)
        self.assertContains(archived, 'method="post"', html=False)
        self.assertContains(archived, "Sus datos y resultados no serán modificados")

        response = self.client.post(self.url(), follow=True)

        self.assertRedirects(response, reverse("experiments:list"))
        self.assertContains(response, "El experimento fue desarchivado correctamente.")
        self.assertContains(response, self.experiment.name)
        self.assertContains(response, "Estado: Consolidado")
        self.assertContains(response, "Resultados")
        self.assertNotContains(response, "Editar")
        self.experiment.refresh_from_db()
        self.assertEqual(self.experiment.status, ExperimentStatus.CONSOLIDATED)
        archived_after = self.client.get(reverse("experiments:archived"))
        self.assertNotContains(archived_after, self.experiment.name)

    def test_invalid_status_does_not_change_or_audit(self):
        Experiment.objects.filter(pk=self.experiment.pk).update(
            status=ExperimentStatus.CONSOLIDATED
        )
        self.client.force_login(self.owner)

        response = self.client.post(self.url(), follow=True)

        self.assertRedirects(response, reverse("experiments:archived"))
        self.experiment.refresh_from_db()
        self.assertEqual(self.experiment.status, ExperimentStatus.CONSOLIDATED)
        self.assertFalse(AuditEvent.objects.exists())
