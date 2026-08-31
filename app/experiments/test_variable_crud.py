"""Web integration tests for researcher variable configuration."""

from django.contrib.auth import get_user_model
from django.core.exceptions import ValidationError
from django.test import TestCase
from django.urls import reverse

from audit.models import AuditAction, AuditEvent
from core.choices import ExperimentStatus, UserRole, VariableType

from .models import Experiment, Variable, VariableOption
from .services import update_variable, update_variable_option


class VariableCrudWebTests(TestCase):
    @classmethod
    def setUpTestData(cls):
        user_model = get_user_model()
        cls.owner = user_model.objects.create_user(
            email="variable-web-owner@example.com",
            password="a-secure-test-password",
            first_name="Variable",
            last_name="Owner",
        )
        cls.other = user_model.objects.create_user(
            email="variable-web-other@example.com",
            password="a-secure-test-password",
            first_name="Other",
            last_name="Researcher",
        )
        cls.admin = user_model.objects.create_user(
            email="variable-web-admin@example.com",
            password="a-secure-test-password",
            first_name="Admin",
            last_name="User",
            role=UserRole.ADMIN,
        )
        cls.experiment = cls.create_experiment(cls.owner, "Owned draft")
        cls.other_experiment = cls.create_experiment(
            cls.other,
            "Other draft",
        )
        cls.choice = Variable.objects.create(
            experiment=cls.experiment,
            name="Dominant hand",
            description="Choose one hand.",
            type=VariableType.SINGLE_CHOICE,
            order=1,
        )
        cls.left = VariableOption.objects.create(
            variable=cls.choice,
            value="Left",
            order=1,
        )
        cls.right = VariableOption.objects.create(
            variable=cls.choice,
            value="Right",
            order=2,
        )
        cls.foreign_variable = Variable.objects.create(
            experiment=cls.other_experiment,
            name="Foreign variable",
            type=VariableType.NUMERIC,
            order=1,
        )

    @classmethod
    def create_experiment(cls, researcher, name, **overrides):
        values = {
            "researcher": researcher,
            "name": name,
            "description": "Variable CRUD web test.",
            "official_attempts": 3,
            "min_wait_time_ms": 1000,
            "max_wait_time_ms": 2000,
        }
        values.update(overrides)
        return Experiment.objects.create(**values)

    def setUp(self):
        self.client.force_login(self.owner)

    def variables_url(self, experiment=None):
        return reverse(
            "experiments:variables",
            kwargs={
                "experiment_pk": (experiment or self.experiment).pk,
            },
        )

    def variable_create_url(self, experiment=None):
        return reverse(
            "experiments:variable_create",
            kwargs={
                "experiment_pk": (experiment or self.experiment).pk,
            },
        )

    def variable_edit_url(self, variable=None, experiment=None):
        return reverse(
            "experiments:variable_edit",
            kwargs={
                "experiment_pk": (experiment or self.experiment).pk,
                "variable_pk": (variable or self.choice).pk,
            },
        )

    def variable_delete_url(self, variable=None, experiment=None):
        return reverse(
            "experiments:variable_delete",
            kwargs={
                "experiment_pk": (experiment or self.experiment).pk,
                "variable_pk": (variable or self.choice).pk,
            },
        )

    def option_create_url(self, variable=None, experiment=None):
        return reverse(
            "experiments:variable_option_create",
            kwargs={
                "experiment_pk": (experiment or self.experiment).pk,
                "variable_pk": (variable or self.choice).pk,
            },
        )

    def option_edit_url(self, option=None, variable=None, experiment=None):
        return reverse(
            "experiments:variable_option_edit",
            kwargs={
                "experiment_pk": (experiment or self.experiment).pk,
                "variable_pk": (variable or self.choice).pk,
                "option_pk": (option or self.left).pk,
            },
        )

    def option_delete_url(self, option=None, variable=None, experiment=None):
        return reverse(
            "experiments:variable_option_delete",
            kwargs={
                "experiment_pk": (experiment or self.experiment).pk,
                "variable_pk": (variable or self.choice).pk,
                "option_pk": (option or self.left).pk,
            },
        )

    def test_list_access_rules_and_owned_content(self):
        self.client.logout()
        anonymous = self.client.get(self.variables_url())
        self.assertEqual(anonymous.status_code, 302)
        self.assertIn(reverse("accounts:login"), anonymous.url)

        self.client.force_login(self.admin)
        self.assertEqual(self.client.get(self.variables_url()).status_code, 403)

        self.client.force_login(self.other)
        self.assertEqual(self.client.get(self.variables_url()).status_code, 404)

        self.client.force_login(self.owner)
        response = self.client.get(self.variables_url())
        self.assertEqual(response.status_code, 200)
        self.assertContains(response, "Variables del experimento")
        self.assertContains(response, self.choice.name)
        self.assertContains(response, self.left.value)
        self.assertNotContains(response, self.foreign_variable.name)

    def test_empty_states_differ_between_draft_and_published(self):
        draft = self.create_experiment(self.owner, "Empty draft")
        draft_response = self.client.get(self.variables_url(draft))
        self.assertContains(
            draft_response,
            "Todavía no configuraste variables para este experimento.",
        )
        self.assertContains(draft_response, "Agregar variable")

        active = self.create_experiment(
            self.owner,
            "Empty active",
            status=ExperimentStatus.ACTIVE,
        )
        active_response = self.client.get(self.variables_url(active))
        self.assertContains(
            active_response,
            "Este experimento no tiene variables configuradas.",
        )
        self.assertNotContains(active_response, "Agregar variable")

    def test_dashboard_links_to_configuration_or_read_only_list(self):
        active = self.create_experiment(
            self.owner,
            "Dashboard active variables",
            status=ExperimentStatus.ACTIVE,
        )

        response = self.client.get(reverse("experiments:list"))

        self.assertContains(response, "Configurar variables")
        self.assertContains(response, "Ver variables")
        self.assertContains(response, self.variables_url(active))

    def test_owner_creates_variable_and_audit_event(self):
        response = self.client.post(
            self.variable_create_url(),
            {
                "name": "Sleep hours",
                "description": "Hours slept last night.",
                "type": VariableType.NUMERIC,
                "order": 2,
                "experiment": self.other_experiment.pk,
            },
        )

        variable = Variable.objects.get(name="Sleep hours")
        self.assertRedirects(response, self.variables_url())
        self.assertEqual(variable.experiment, self.experiment)
        event = AuditEvent.objects.get(
            action=AuditAction.EXPERIMENT_UPDATED,
            metadata__change_type="VARIABLE_CREATED",
        )
        self.assertEqual(event.experiment, self.experiment)
        self.assertEqual(event.metadata["variable_id"], variable.pk)

    def test_invalid_variable_data_does_not_create_or_audit(self):
        before = Variable.objects.count()

        response = self.client.post(
            self.variable_create_url(),
            {
                "name": "",
                "description": "",
                "type": "INVALID",
                "order": 0,
            },
        )

        self.assertEqual(response.status_code, 200)
        self.assertEqual(Variable.objects.count(), before)
        self.assertFalse(AuditEvent.objects.exists())

    def test_create_access_rejects_admin_and_other_researcher(self):
        self.client.force_login(self.admin)
        self.assertEqual(self.client.get(self.variable_create_url()).status_code, 403)

        self.client.force_login(self.other)
        self.assertEqual(self.client.get(self.variable_create_url()).status_code, 404)

    def test_variable_can_be_edited_without_changing_its_experiment(self):
        response = self.client.post(
            self.variable_edit_url(),
            {
                "name": "Preferred hand",
                "description": "Updated.",
                "type": VariableType.MULTIPLE_CHOICE,
                "order": 1,
                "experiment": self.other_experiment.pk,
            },
        )

        self.choice.refresh_from_db()
        self.assertRedirects(response, self.variables_url())
        self.assertEqual(self.choice.name, "Preferred hand")
        self.assertEqual(self.choice.type, VariableType.MULTIPLE_CHOICE)
        self.assertEqual(self.choice.experiment, self.experiment)
        self.assertTrue(
            AuditEvent.objects.filter(
                metadata__change_type="VARIABLE_UPDATED"
            ).exists()
        )

    def test_choice_type_cannot_change_to_numeric_while_options_exist(self):
        response = self.client.post(
            self.variable_edit_url(),
            {
                "name": self.choice.name,
                "description": self.choice.description or "",
                "type": VariableType.NUMERIC,
                "order": self.choice.order,
            },
        )

        self.assertEqual(response.status_code, 200)
        self.assertContains(
            response,
            "Eliminá primero las opciones configuradas antes de cambiar el tipo de variable.",
        )
        self.choice.refresh_from_db()
        self.assertEqual(self.choice.type, VariableType.SINGLE_CHOICE)
        self.assertFalse(AuditEvent.objects.exists())

    def test_service_rejects_unsafe_type_change_and_does_not_audit_noops(self):
        with self.assertRaisesMessage(
            ValidationError,
            "Eliminá primero las opciones configuradas antes de cambiar el tipo de variable.",
        ):
            update_variable(
                variable=self.choice,
                actor=self.owner,
                name=self.choice.name,
                description=self.choice.description,
                variable_type=VariableType.NUMERIC,
                order=self.choice.order,
            )

        unchanged_variable = update_variable(
            variable=self.choice,
            actor=self.owner,
            name=self.choice.name,
            description=self.choice.description,
            variable_type=self.choice.type,
            order=self.choice.order,
        )
        unchanged_option = update_variable_option(
            option=self.left,
            actor=self.owner,
            value=self.left.value,
            order=self.left.order,
        )

        self.assertEqual(unchanged_variable.pk, self.choice.pk)
        self.assertEqual(unchanged_option.pk, self.left.pk)
        self.assertFalse(AuditEvent.objects.exists())

    def test_nested_variable_from_another_experiment_returns_404(self):
        self.assertEqual(
            self.client.get(
                self.variable_edit_url(variable=self.foreign_variable)
            ).status_code,
            404,
        )

    def test_variable_delete_is_post_only_and_cascades_options(self):
        self.assertEqual(self.client.get(self.variable_delete_url()).status_code, 405)

        response = self.client.post(self.variable_delete_url())

        self.assertRedirects(response, self.variables_url())
        self.assertFalse(Variable.objects.filter(pk=self.choice.pk).exists())
        self.assertFalse(VariableOption.objects.filter(pk=self.left.pk).exists())
        self.assertTrue(
            AuditEvent.objects.filter(
                metadata__change_type="VARIABLE_DELETED"
            ).exists()
        )

    def test_single_and_multiple_choice_accept_option_creation(self):
        multiple = Variable.objects.create(
            experiment=self.experiment,
            name="Devices",
            type=VariableType.MULTIPLE_CHOICE,
            order=2,
        )
        for variable, value, order in (
            (self.choice, "Ambidextrous", 3),
            (multiple, "Notebook", 1),
        ):
            with self.subTest(variable_type=variable.type):
                response = self.client.post(
                    self.option_create_url(variable=variable),
                    {"value": value, "order": order},
                )
                self.assertRedirects(response, self.variables_url())
                self.assertTrue(variable.options.filter(value=value).exists())

        self.assertEqual(
            AuditEvent.objects.filter(
                metadata__change_type="VARIABLE_OPTION_CREATED"
            ).count(),
            2,
        )

    def test_numeric_and_boolean_reject_direct_option_post(self):
        for order, variable_type in enumerate(
            (VariableType.NUMERIC, VariableType.BOOLEAN),
            start=2,
        ):
            variable = Variable.objects.create(
                experiment=self.experiment,
                name=f"No options {variable_type}",
                type=variable_type,
                order=order,
            )
            with self.subTest(variable_type=variable_type):
                response = self.client.post(
                    self.option_create_url(variable=variable),
                    {"value": "Manipulated", "order": 1},
                )
                self.assertEqual(response.status_code, 200)
                self.assertFalse(variable.options.exists())

        self.assertFalse(AuditEvent.objects.exists())

    def test_duplicate_option_is_rejected_without_audit(self):
        response = self.client.post(
            self.option_create_url(),
            {"value": self.left.value, "order": 3},
        )

        self.assertEqual(response.status_code, 200)
        self.assertEqual(
            self.choice.options.filter(value=self.left.value).count(),
            1,
        )
        self.assertFalse(AuditEvent.objects.exists())

    def test_option_update_and_delete_are_nested_and_audited(self):
        foreign_option = VariableOption.objects.create(
            variable=Variable.objects.create(
                experiment=self.experiment,
                name="Other choice",
                type=VariableType.SINGLE_CHOICE,
                order=2,
            ),
            value="Foreign",
            order=1,
        )
        self.assertEqual(
            self.client.get(self.option_edit_url(option=foreign_option)).status_code,
            404,
        )

        update_response = self.client.post(
            self.option_edit_url(),
            {"value": "Left updated", "order": 1},
        )
        self.left.refresh_from_db()
        self.assertRedirects(update_response, self.variables_url())
        self.assertEqual(self.left.value, "Left updated")

        self.assertEqual(self.client.get(self.option_delete_url()).status_code, 405)
        delete_response = self.client.post(self.option_delete_url())
        self.assertRedirects(delete_response, self.variables_url())
        self.assertFalse(VariableOption.objects.filter(pk=self.left.pk).exists())
        self.assertTrue(
            AuditEvent.objects.filter(
                metadata__change_type="VARIABLE_OPTION_UPDATED"
            ).exists()
        )
        self.assertTrue(
            AuditEvent.objects.filter(
                metadata__change_type="VARIABLE_OPTION_DELETED"
            ).exists()
        )

    def test_all_writes_are_forbidden_in_every_non_draft_state(self):
        for status in (
            ExperimentStatus.ACTIVE,
            ExperimentStatus.FINISHED,
            ExperimentStatus.CONSOLIDATED,
            ExperimentStatus.ARCHIVED,
        ):
            experiment = self.create_experiment(
                self.owner,
                f"Web immutable {status}",
                status=status,
            )
            variable = Variable.objects.create(
                experiment=experiment,
                name="Immutable choice",
                type=VariableType.SINGLE_CHOICE,
                order=1,
            )
            option = VariableOption.objects.create(
                variable=variable,
                value="Immutable option",
                order=1,
            )
            requests = (
                ("get", self.variable_create_url(experiment)),
                ("post", self.variable_create_url(experiment)),
                ("get", self.variable_edit_url(variable, experiment)),
                ("post", self.variable_delete_url(variable, experiment)),
                ("get", self.option_create_url(variable, experiment)),
                ("get", self.option_edit_url(option, variable, experiment)),
                ("post", self.option_delete_url(option, variable, experiment)),
            )
            for method, url in requests:
                with self.subTest(status=status, method=method, url=url):
                    response = getattr(self.client, method)(url)
                    self.assertEqual(response.status_code, 403)

            read_only = self.client.get(self.variables_url(experiment))
            self.assertEqual(read_only.status_code, 200)
            self.assertContains(
                read_only,
                "La configuración de variables quedó bloqueada al publicar el experimento.",
            )
            self.assertNotContains(read_only, "Agregar variable")
            self.assertNotContains(read_only, ">Editar<", html=False)
            self.assertNotContains(read_only, ">Eliminar<", html=False)
            self.assertFalse(AuditEvent.objects.filter(experiment=experiment).exists())
