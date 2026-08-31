"""Tests for researcher-facing result visibility and confirmations."""

from pathlib import Path

from django.contrib.auth import get_user_model
from django.contrib.staticfiles import finders
from django.test import TestCase
from django.urls import reverse
from django.utils import timezone

from audit.models import AuditAction, AuditEvent
from core.choices import ExperimentStatus

from .models import Experiment


VISIBILITY_FIELDS = (
    "show_average",
    "show_median",
    "show_minimum",
    "show_maximum",
    "show_valid_attempts",
    "show_invalid_attempts",
)


class ExperimentVisibilityConfigurationTests(TestCase):
    """Validate visibility configuration across the experiment lifecycle."""

    @classmethod
    def setUpTestData(cls):
        user_model = get_user_model()
        cls.owner = user_model.objects.create_user(
            email="visibility-owner@example.com",
            password="a-secure-test-password",
            first_name="Visibility",
            last_name="Owner",
        )
        cls.other_researcher = user_model.objects.create_user(
            email="visibility-other@example.com",
            password="a-secure-test-password",
            first_name="Visibility",
            last_name="Other",
        )

    def setUp(self):
        self.experiment = Experiment.objects.create(
            researcher=self.owner,
            name="Visibility experiment",
            description="Researcher visibility configuration tests.",
            participant_limit=20,
            practice_attempts=2,
            official_attempts=5,
            min_wait_time_ms=1000,
            max_wait_time_ms=3000,
            minimum_valid_reaction_time_ms=100,
            maximum_valid_reaction_time_ms=1500,
        )

    def edit_url(self):
        return reverse("experiments:edit", args=[self.experiment.pk])

    def draft_data(self, **overrides):
        data = {
            "name": self.experiment.name,
            "description": self.experiment.description,
            "closing_date": "",
            "participant_limit": str(self.experiment.participant_limit),
            "practice_attempts": str(self.experiment.practice_attempts),
            "official_attempts": str(self.experiment.official_attempts),
            "min_wait_time_ms": str(self.experiment.min_wait_time_ms),
            "max_wait_time_ms": str(self.experiment.max_wait_time_ms),
            "minimum_valid_reaction_time_ms": str(
                self.experiment.minimum_valid_reaction_time_ms
            ),
            "maximum_valid_reaction_time_ms": str(
                self.experiment.maximum_valid_reaction_time_ms
            ),
        }
        data.update(overrides)
        return data

    def assert_draft_flag_can_be_enabled(self, field_name):
        self.client.force_login(self.owner)

        response = self.client.post(
            self.edit_url(),
            self.draft_data(**{field_name: "on"}),
        )

        self.assertRedirects(response, reverse("experiments:list"))
        self.experiment.refresh_from_db()
        self.assertIs(getattr(self.experiment, field_name), True)

    def test_researcher_can_configure_show_average(self):
        self.assert_draft_flag_can_be_enabled("show_average")

    def test_researcher_can_configure_show_median(self):
        self.assert_draft_flag_can_be_enabled("show_median")

    def test_researcher_can_configure_show_minimum(self):
        self.assert_draft_flag_can_be_enabled("show_minimum")

    def test_researcher_can_configure_show_maximum(self):
        self.assert_draft_flag_can_be_enabled("show_maximum")

    def test_researcher_can_configure_show_valid_attempts(self):
        self.assert_draft_flag_can_be_enabled("show_valid_attempts")

    def test_researcher_can_configure_show_invalid_attempts(self):
        self.assert_draft_flag_can_be_enabled("show_invalid_attempts")

    def test_combination_of_flags_is_persisted(self):
        self.client.force_login(self.owner)

        response = self.client.post(
            self.edit_url(),
            self.draft_data(
                show_average="on",
                show_minimum="on",
                show_invalid_attempts="on",
            ),
        )

        self.assertRedirects(response, reverse("experiments:list"))
        self.experiment.refresh_from_db()
        self.assertIs(self.experiment.show_average, True)
        self.assertIs(self.experiment.show_minimum, True)
        self.assertIs(self.experiment.show_invalid_attempts, True)
        self.assertIs(self.experiment.show_median, False)
        self.assertIs(self.experiment.show_maximum, False)
        self.assertIs(self.experiment.show_valid_attempts, False)

    def test_unchecked_flags_are_persisted_as_false(self):
        Experiment.objects.filter(pk=self.experiment.pk).update(
            **{field_name: True for field_name in VISIBILITY_FIELDS}
        )
        self.client.force_login(self.owner)

        response = self.client.post(self.edit_url(), self.draft_data())

        self.assertRedirects(response, reverse("experiments:list"))
        self.experiment.refresh_from_db()
        for field_name in VISIBILITY_FIELDS:
            with self.subTest(field=field_name):
                self.assertIs(getattr(self.experiment, field_name), False)

    def test_active_experiment_allows_only_operational_and_visibility_changes(self):
        activation_date = timezone.now()
        Experiment.objects.filter(pk=self.experiment.pk).update(
            status=ExperimentStatus.ACTIVE,
            activation_date=activation_date,
        )
        original_methodology = {
            "name": self.experiment.name,
            "description": self.experiment.description,
            "practice_attempts": self.experiment.practice_attempts,
            "official_attempts": self.experiment.official_attempts,
            "min_wait_time_ms": self.experiment.min_wait_time_ms,
            "max_wait_time_ms": self.experiment.max_wait_time_ms,
            "minimum_valid_reaction_time_ms": (
                self.experiment.minimum_valid_reaction_time_ms
            ),
            "maximum_valid_reaction_time_ms": (
                self.experiment.maximum_valid_reaction_time_ms
            ),
        }
        self.client.force_login(self.owner)

        response = self.client.post(
            self.edit_url(),
            {
                "closing_date": "",
                "participant_limit": "20",
                "show_median": "on",
                "show_valid_attempts": "on",
                "name": "Manipulated name",
                "official_attempts": "99",
            },
        )

        self.assertRedirects(response, reverse("experiments:list"))
        self.experiment.refresh_from_db()
        self.assertIs(self.experiment.show_median, True)
        self.assertIs(self.experiment.show_valid_attempts, True)
        for field_name, original_value in original_methodology.items():
            with self.subTest(field=field_name):
                self.assertEqual(
                    getattr(self.experiment, field_name),
                    original_value,
                )
        event = AuditEvent.objects.get()
        self.assertEqual(event.action, AuditAction.EXPERIMENT_UPDATED)
        self.assertEqual(
            event.metadata["changed_fields"],
            ["show_median", "show_valid_attempts"],
        )

    def test_final_states_reject_visibility_changes(self):
        self.client.force_login(self.owner)

        for status in (
            ExperimentStatus.FINISHED,
            ExperimentStatus.CONSOLIDATED,
            ExperimentStatus.ARCHIVED,
        ):
            with self.subTest(status=status):
                Experiment.objects.filter(pk=self.experiment.pk).update(
                    status=status,
                    show_average=False,
                )

                response = self.client.post(
                    self.edit_url(),
                    {"show_average": "on"},
                )

                self.assertEqual(response.status_code, 403)
                self.experiment.refresh_from_db()
                self.assertIs(self.experiment.show_average, False)

        self.assertFalse(AuditEvent.objects.exists())

    def test_other_researcher_cannot_modify_visibility_flags(self):
        self.client.force_login(self.other_researcher)

        response = self.client.post(
            self.edit_url(),
            self.draft_data(show_average="on"),
        )

        self.assertEqual(response.status_code, 404)
        self.experiment.refresh_from_db()
        self.assertIs(self.experiment.show_average, False)
        self.assertFalse(AuditEvent.objects.exists())

    def test_creation_form_persists_visibility_configuration(self):
        self.client.force_login(self.owner)

        response = self.client.post(
            reverse("experiments:create"),
            self.draft_data(
                name="Created with visibility",
                show_maximum="on",
                show_invalid_attempts="on",
            ),
        )

        self.assertRedirects(response, reverse("experiments:list"))
        created = Experiment.objects.get(name="Created with visibility")
        self.assertIs(created.show_maximum, True)
        self.assertIs(created.show_invalid_attempts, True)
        self.assertIs(created.show_average, False)


class ExperimentSensitiveActionConfirmationTests(TestCase):
    """Keep sensitive lifecycle actions POST-only and confirm in the UI."""

    @classmethod
    def setUpTestData(cls):
        cls.owner = get_user_model().objects.create_user(
            email="confirmation-owner@example.com",
            password="a-secure-test-password",
            first_name="Confirmation",
            last_name="Owner",
        )

    def setUp(self):
        self.draft = Experiment.objects.create(
            researcher=self.owner,
            name="Draft confirmation",
            description="Ready to publish.",
            practice_attempts=2,
            official_attempts=5,
            min_wait_time_ms=1000,
            max_wait_time_ms=3000,
        )
        self.active = Experiment.objects.create(
            researcher=self.owner,
            name="Active confirmation",
            description="Ready to finish.",
            status=ExperimentStatus.ACTIVE,
            activation_date=timezone.now(),
            practice_attempts=2,
            official_attempts=5,
            min_wait_time_ms=1000,
            max_wait_time_ms=3000,
        )
        self.client.force_login(self.owner)

    def test_publish_form_keeps_post_csrf_and_confirmation(self):
        response = self.client.get(reverse("experiments:list"))
        publish_url = reverse("experiments:publish", args=[self.draft.pk])

        self.assertContains(response, f'action="{publish_url}"', html=False)
        self.assertContains(response, 'method="post"', html=False)
        self.assertContains(response, "csrfmiddlewaretoken")
        self.assertContains(
            response,
            "¿Querés publicar este experimento? Pasará a estado Activo",
        )

    def test_finish_form_keeps_post_csrf_and_confirmation(self):
        response = self.client.get(reverse("experiments:list"))
        finish_url = reverse("experiments:finish", args=[self.active.pk])

        self.assertContains(response, f'action="{finish_url}"', html=False)
        self.assertContains(response, 'method="post"', html=False)
        self.assertContains(response, "csrfmiddlewaretoken")
        self.assertContains(
            response,
            "¿Querés finalizar este experimento? Pasará a estado Finalizado",
        )

    def test_confirmation_script_cancels_submission_with_prevent_default(self):
        script_path = finders.find("js/result-confirmations.js")

        self.assertIsNotNone(script_path)
        source = Path(script_path).read_text(encoding="utf-8")
        self.assertIn('querySelectorAll("[data-confirm-submit]")', source)
        self.assertIn("if (!window.confirm", source)
        self.assertIn("event.preventDefault()", source)

    def test_dashboard_loads_shared_confirmation_script(self):
        response = self.client.get(reverse("experiments:list"))

        self.assertContains(response, "js/result-confirmations.js")

