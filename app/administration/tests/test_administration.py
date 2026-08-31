"""Tests for Chronex's functional administration interface."""

from datetime import timedelta
from unittest.mock import patch

from django.contrib import admin
from django.core import mail
from django.contrib.auth import get_user_model
from django.core.exceptions import PermissionDenied
from django.test import Client, TestCase
from django.urls import reverse
from django.utils import timezone

from analysis.models import AnalysisResult
from audit.models import AuditAction, AuditEvent
from core.choices import ExperimentStatus, UserRole
from experiments.models import Experiment, Variable, VariableOption
from participations.models import Participation, VariableResponse
from reaction_test.models import ReactionAttempt

from administration.services import (
    create_researcher,
    set_researcher_active_state,
    update_researcher,
)


User = get_user_model()
PASSWORD = "Test-password-497!"


def create_experiment(researcher, name="Reaction study", **overrides):
    values = {
        "researcher": researcher,
        "name": name,
        "description": "Administrative supervision test.",
        "official_attempts": 5,
        "practice_attempts": 2,
        "min_wait_time_ms": 1000,
        "max_wait_time_ms": 2000,
    }
    values.update(overrides)
    return Experiment.objects.create(**values)


class AdministrationFixtureMixin:
    @classmethod
    def setUpTestData(cls):
        cls.admin_user = User.objects.create_superuser(
            email="admin@example.com",
            password=PASSWORD,
            first_name="Ana",
            last_name="Admin",
        )
        cls.researcher = User.objects.create_user(
            email="researcher@example.com",
            password=PASSWORD,
            first_name="Rita",
            last_name="Researcher",
        )


class AdministrationAccessTests(AdministrationFixtureMixin, TestCase):
    def test_anonymous_is_redirected_and_researcher_is_forbidden(self):
        url = reverse("administration:dashboard")
        response = self.client.get(url)
        self.assertEqual(response.status_code, 302)
        self.assertIn(reverse("accounts:login"), response.url)
        self.client.force_login(self.researcher)
        self.assertEqual(self.client.get(url).status_code, 403)

    def test_admin_can_access_dashboard_and_navigation_uses_owned_panel(self):
        self.client.force_login(self.admin_user)
        response = self.client.get(reverse("administration:dashboard"))
        self.assertEqual(response.status_code, 200)
        self.assertContains(response, "Panel administrativo")
        self.assertContains(response, reverse("administration:researcher_list"))
        self.assertNotContains(response, reverse("admin:index"))

    def test_role_based_login_destinations(self):
        admin_response = self.client.post(
            reverse("accounts:login"),
            {"username": self.admin_user.email, "password": PASSWORD},
        )
        self.assertRedirects(
            admin_response,
            reverse("administration:dashboard"),
        )
        self.client.post(reverse("accounts:logout"))
        researcher_response = self.client.post(
            reverse("accounts:login"),
            {"username": self.researcher.email, "password": PASSWORD},
        )
        self.assertRedirects(
            researcher_response,
            reverse("experiments:list"),
        )

    def test_inactive_admin_cannot_log_in(self):
        self.admin_user.is_active = False
        self.admin_user.save()
        response = self.client.post(
            reverse("accounts:login"),
            {"username": self.admin_user.email, "password": PASSWORD},
        )
        self.assertEqual(response.status_code, 200)
        self.assertFalse(response.wsgi_request.user.is_authenticated)


class ResearcherServiceTests(AdministrationFixtureMixin, TestCase):
    def test_create_researcher_forces_privileges_hashes_password_and_audits(self):
        researcher = create_researcher(
            actor=self.admin_user,
            first_name="New",
            last_name="Researcher",
            email="NEW@Example.com",
            password=PASSWORD,
        )
        self.assertEqual(researcher.email, "new@example.com")
        self.assertEqual(researcher.role, UserRole.RESEARCHER)
        self.assertTrue(researcher.is_active)
        self.assertFalse(researcher.is_superuser)
        self.assertTrue(researcher.check_password(PASSWORD))
        event = AuditEvent.objects.get(action=AuditAction.USER_CREATED)
        self.assertEqual(event.actor, self.admin_user)
        self.assertEqual(event.metadata["target_user_id"], researcher.pk)

    def test_non_admin_cannot_create_and_admin_target_cannot_be_updated(self):
        with self.assertRaises(PermissionDenied):
            create_researcher(
                actor=self.researcher,
                first_name="No",
                last_name="Access",
                email="no@example.com",
                password=PASSWORD,
            )
        with self.assertRaises(PermissionDenied):
            update_researcher(
                actor=self.admin_user,
                target=self.admin_user,
                first_name="Changed",
                last_name="Admin",
                email=self.admin_user.email,
            )

    @patch("administration.services.record_audit_event")
    def test_audit_failure_rolls_back_creation(self, record_event):
        record_event.side_effect = RuntimeError("audit unavailable")
        with self.assertRaises(RuntimeError):
            create_researcher(
                actor=self.admin_user,
                first_name="Rollback",
                last_name="Create",
                email="rollback-create@example.com",
                password=PASSWORD,
            )
        self.assertFalse(User.objects.filter(email="rollback-create@example.com").exists())

    def test_update_preserves_privileges_and_audits_changed_fields(self):
        updated = update_researcher(
            actor=self.admin_user,
            target=self.researcher,
            first_name="Updated",
            last_name="Identity",
            email="updated@example.com",
        )
        self.assertEqual(updated.role, UserRole.RESEARCHER)
        self.assertFalse(updated.is_superuser)
        event = AuditEvent.objects.get(action=AuditAction.USER_UPDATED)
        self.assertCountEqual(
            event.metadata["changed_fields"],
            ["first_name", "last_name", "email"],
        )

    @patch("administration.services.record_audit_event")
    def test_audit_failure_rolls_back_update(self, record_event):
        record_event.side_effect = RuntimeError("audit unavailable")
        with self.assertRaises(RuntimeError):
            update_researcher(
                actor=self.admin_user,
                target=self.researcher,
                first_name="Rollback",
                last_name=self.researcher.last_name,
                email=self.researcher.email,
            )
        self.researcher.refresh_from_db()
        self.assertEqual(self.researcher.first_name, "Rita")

    def test_logical_deactivation_and_reactivation_are_audited(self):
        deactivated = set_researcher_active_state(
            actor=self.admin_user,
            target=self.researcher,
            is_active=False,
        )
        self.assertFalse(deactivated.is_active)
        self.assertTrue(User.objects.filter(pk=self.researcher.pk).exists())
        activated = set_researcher_active_state(
            actor=self.admin_user,
            target=deactivated,
            is_active=True,
        )
        self.assertTrue(activated.is_active)
        self.assertEqual(
            AuditEvent.objects.filter(
                action=AuditAction.USER_STATUS_CHANGED
            ).count(),
            2,
        )

    def test_admin_accounts_cannot_be_status_targets(self):
        with self.assertRaises(PermissionDenied):
            set_researcher_active_state(
                actor=self.admin_user,
                target=self.admin_user,
                is_active=False,
            )
        self.admin_user.refresh_from_db()
        self.assertTrue(self.admin_user.is_active)


class ResearcherWebTests(AdministrationFixtureMixin, TestCase):
    def setUp(self):
        self.client.force_login(self.admin_user)

    def test_create_ignores_privilege_escalation_fields(self):
        response = self.client.post(
            reverse("administration:researcher_create"),
            {
                "first_name": "Web",
                "last_name": "Researcher",
                "email": "web@example.com",
                "password1": PASSWORD,
                "password2": PASSWORD,
                "role": UserRole.ADMIN,
                "is_staff": "true",
                "is_superuser": "true",
            },
        )
        created = User.objects.get(email="web@example.com")
        self.assertEqual(response.status_code, 302)
        self.assertEqual(created.role, UserRole.RESEARCHER)
        self.assertFalse(created.is_superuser)

    def test_duplicate_email_and_weak_password_are_rejected(self):
        duplicate = self.client.post(
            reverse("administration:researcher_create"),
            {
                "first_name": "Duplicate",
                "last_name": "Email",
                "email": self.researcher.email,
                "password1": PASSWORD,
                "password2": PASSWORD,
            },
        )
        weak = self.client.post(
            reverse("administration:researcher_create"),
            {
                "first_name": "Weak",
                "last_name": "Password",
                "email": "weak@example.com",
                "password1": "123",
                "password2": "123",
            },
        )
        self.assertEqual(duplicate.status_code, 200)
        self.assertEqual(weak.status_code, 200)
        self.assertFalse(User.objects.filter(email="weak@example.com").exists())

    def test_list_search_filter_detail_and_admin_exclusion(self):
        inactive = User.objects.create_user(
            email="inactive@example.com",
            password=PASSWORD,
            first_name="Inactive",
            last_name="Person",
            is_active=False,
        )
        list_url = reverse("administration:researcher_list")
        response = self.client.get(list_url, {"q": "Rita"})
        filtered = self.client.get(list_url, {"active": "0"})
        detail = self.client.get(
            reverse("administration:researcher_detail", args=[inactive.pk])
        )
        self.assertContains(response, self.researcher.email)
        self.assertNotContains(response, self.admin_user.email)
        self.assertContains(filtered, inactive.email)
        self.assertNotContains(filtered, self.researcher.email)
        self.assertEqual(detail.status_code, 200)
        self.assertEqual(
            self.client.get(
                reverse(
                    "administration:researcher_detail",
                    args=[self.admin_user.pk],
                )
            ).status_code,
            404,
        )

    def test_update_ignores_privilege_fields(self):
        response = self.client.post(
            reverse(
                "administration:researcher_update",
                args=[self.researcher.pk],
            ),
            {
                "first_name": "Changed",
                "last_name": "Researcher",
                "email": "changed@example.com",
                "role": UserRole.ADMIN,
                "is_superuser": "true",
            },
        )
        self.researcher.refresh_from_db()
        self.assertEqual(response.status_code, 302)
        self.assertEqual(self.researcher.role, UserRole.RESEARCHER)
        self.assertFalse(self.researcher.is_superuser)

    def test_status_change_requires_post_and_preserves_row(self):
        url = reverse(
            "administration:researcher_deactivate",
            args=[self.researcher.pk],
        )
        self.assertEqual(self.client.get(url).status_code, 405)
        response = self.client.post(url)
        self.assertEqual(response.status_code, 302)
        self.researcher.refresh_from_db()
        self.assertFalse(self.researcher.is_active)

    def test_csrf_is_enforced_for_deactivation(self):
        csrf_client = Client(enforce_csrf_checks=True)
        csrf_client.force_login(self.admin_user)
        url = reverse(
            "administration:researcher_deactivate",
            args=[self.researcher.pk],
        )
        self.assertEqual(csrf_client.post(url).status_code, 403)
        self.assertTrue(User.objects.get(pk=self.researcher.pk).is_active)

    def test_pages_out_of_range_are_handled_by_existing_pagination(self):
        response = self.client.get(
            reverse("administration:researcher_list"),
            {"page": "99999"},
        )
        self.assertEqual(response.status_code, 200)

    def test_researcher_password_reset_respects_active_state(self):
        response = self.client.post(
            reverse("accounts:password_reset"),
            {"email": self.researcher.email},
        )
        self.assertRedirects(response, reverse("accounts:password_reset_done"))
        self.assertEqual(len(mail.outbox), 1)
        self.researcher.is_active = False
        self.researcher.save()
        mail.outbox.clear()
        self.client.post(
            reverse("accounts:password_reset"),
            {"email": self.researcher.email},
        )
        self.assertEqual(mail.outbox, [])


class SupervisionAndAuditTests(AdministrationFixtureMixin, TestCase):
    @classmethod
    def setUpTestData(cls):
        super().setUpTestData()
        cls.experiment = create_experiment(cls.researcher)
        cls.event = AuditEvent.objects.create(
            action=AuditAction.EXPERIMENT_CREATED,
            actor=cls.admin_user,
            actor_identifier=cls.admin_user.email,
            experiment=cls.experiment,
            ip_address="127.0.0.1",
            metadata={"source": "test"},
        )

    def setUp(self):
        self.client.force_login(self.admin_user)

    def test_global_experiment_search_filter_and_read_only_detail(self):
        list_url = reverse("administration:experiment_list")
        self.assertContains(
            self.client.get(list_url, {"q": "Reaction"}),
            self.experiment.name,
        )
        self.assertContains(
            self.client.get(list_url, {"q": self.researcher.email}),
            self.experiment.name,
        )
        self.assertContains(
            self.client.get(list_url, {"status": ExperimentStatus.DRAFT}),
            self.experiment.name,
        )
        detail = self.client.get(
            reverse(
                "administration:experiment_detail",
                args=[self.experiment.pk],
            )
        )
        self.assertEqual(detail.status_code, 200)
        for forbidden in ("Publicar", "Finalizar", "Consolidar", "Archivar"):
            self.assertNotContains(detail, forbidden)

    def test_researcher_cannot_access_supervision(self):
        self.client.force_login(self.researcher)
        self.assertEqual(
            self.client.get(reverse("administration:experiment_list")).status_code,
            403,
        )

    def test_audit_filters_and_detail_render_metadata(self):
        list_url = reverse("administration:audit_list")
        responses = (
            self.client.get(list_url, {"action": self.event.action}),
            self.client.get(list_url, {"q": self.admin_user.email}),
            self.client.get(list_url, {"experiment": self.experiment.pk}),
            self.client.get(
                list_url,
                {"date_from": (timezone.now() - timedelta(days=1)).date()},
            ),
        )
        for response in responses:
            self.assertContains(response, self.event.get_action_display())
        detail = self.client.get(
            reverse("administration:audit_detail", args=[self.event.pk])
        )
        self.assertContains(detail, "source")
        self.assertContains(detail, "test")
        self.assertEqual(
            self.client.post(
                reverse("administration:audit_detail", args=[self.event.pk]),
                {"metadata": "changed"},
            ).status_code,
            405,
        )

    def test_long_list_pages_are_lenient_and_empty_results_render(self):
        for url in (
            reverse("administration:experiment_list"),
            reverse("administration:audit_list"),
        ):
            with self.subTest(url=url):
                response = self.client.get(url, {"page": "99999"})
                self.assertEqual(response.status_code, 200)
        empty_experiments = self.client.get(
            reverse("administration:experiment_list"),
            {"q": "definitely-missing"},
        )
        empty_audit = self.client.get(
            reverse("administration:audit_list"),
            {"q": "definitely-missing"},
        )
        self.assertContains(empty_experiments, "No se encontraron experimentos")
        self.assertContains(empty_audit, "No se encontraron eventos")


class TechnicalAdminReadOnlyTests(AdministrationFixtureMixin, TestCase):
    def test_user_and_scientific_models_are_read_only(self):
        models = (
            User,
            Experiment,
            Variable,
            VariableOption,
            Participation,
            VariableResponse,
            ReactionAttempt,
            AnalysisResult,
            AuditEvent,
        )
        for model in models:
            with self.subTest(model=model.__name__):
                model_admin = admin.site._registry[model]
                self.assertFalse(model_admin.has_add_permission(None))
                self.assertFalse(model_admin.has_change_permission(None))
                self.assertFalse(model_admin.has_delete_permission(None))

    def test_createsuperuser_manager_path_remains_available(self):
        created = User.objects.create_superuser(
            email="second-admin@example.com",
            password=PASSWORD,
            first_name="Second",
            last_name="Admin",
        )
        self.assertEqual(created.role, UserRole.ADMIN)
        self.assertTrue(created.is_superuser)
        self.assertTrue(created.is_staff)
