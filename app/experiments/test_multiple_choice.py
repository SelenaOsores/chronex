"""Coverage for multiple-choice variables and configuration immutability."""

from django.contrib.auth import get_user_model
from django.core.exceptions import PermissionDenied, ValidationError
from django.test import TestCase
from django.urls import reverse

from audit.models import AuditEvent
from core.choices import ExperimentStatus, VariableType

from .models import Experiment, Variable, VariableOption
from .services import (
    create_variable,
    create_variable_option,
    delete_variable,
    delete_variable_option,
    publish_experiment,
    update_variable,
    update_variable_option,
)


class MultipleChoicePublicationTests(TestCase):
    @classmethod
    def setUpTestData(cls):
        cls.researcher = get_user_model().objects.create_user(
            email="multiple-publication@example.com",
            password="a-secure-test-password",
            first_name="Multiple",
            last_name="Researcher",
        )

    def create_experiment(self, name="Multiple-choice experiment"):
        return Experiment.objects.create(
            researcher=self.researcher,
            name=name,
            description="A complete experiment description.",
            practice_attempts=1,
            official_attempts=3,
            min_wait_time_ms=1000,
            max_wait_time_ms=2000,
        )

    def test_multiple_choice_variable_accepts_ordered_options(self):
        experiment = self.create_experiment()
        variable = Variable.objects.create(
            experiment=experiment,
            name="Devices",
            type=VariableType.MULTIPLE_CHOICE,
            order=1,
        )
        second = VariableOption.objects.create(
            variable=variable,
            value="Phone",
            order=2,
        )
        first = VariableOption.objects.create(
            variable=variable,
            value="Notebook",
            order=1,
        )

        self.assertEqual(
            list(variable.options.all()),
            [first, second],
        )

    def test_valid_multiple_choice_variable_can_be_published(self):
        experiment = self.create_experiment()
        variable = Variable.objects.create(
            experiment=experiment,
            name="Devices",
            type=VariableType.MULTIPLE_CHOICE,
            order=1,
        )
        VariableOption.objects.create(variable=variable, value="Phone", order=1)
        VariableOption.objects.create(variable=variable, value="Notebook", order=2)

        published = publish_experiment(
            experiment=experiment,
            actor=self.researcher,
        )

        self.assertEqual(published.status, ExperimentStatus.ACTIVE)
        self.assertEqual(AuditEvent.objects.count(), 1)

    def test_multiple_choice_with_fewer_than_two_options_is_not_published(self):
        experiment = self.create_experiment()
        variable = Variable.objects.create(
            experiment=experiment,
            name="Devices",
            type=VariableType.MULTIPLE_CHOICE,
            order=1,
        )
        VariableOption.objects.create(variable=variable, value="Phone", order=1)

        with self.assertRaises(ValidationError) as context:
            publish_experiment(
                experiment=experiment,
                actor=self.researcher,
            )

        self.assertIn("variables", context.exception.message_dict)
        experiment.refresh_from_db()
        self.assertEqual(experiment.status, ExperimentStatus.DRAFT)
        self.assertFalse(AuditEvent.objects.exists())


class VariableConfigurationImmutabilityTests(TestCase):
    @classmethod
    def setUpTestData(cls):
        cls.researcher = get_user_model().objects.create_user(
            email="immutable-variables@example.com",
            password="a-secure-test-password",
            first_name="Immutable",
            last_name="Researcher",
        )

    def create_configuration(self, status):
        experiment = Experiment.objects.create(
            researcher=self.researcher,
            name=f"Immutable {status}",
            description="Configuration must be immutable outside draft.",
            official_attempts=3,
            min_wait_time_ms=1000,
            max_wait_time_ms=2000,
        )
        variable = Variable.objects.create(
            experiment=experiment,
            name="Devices",
            type=VariableType.MULTIPLE_CHOICE,
            order=1,
        )
        option = VariableOption.objects.create(
            variable=variable,
            value="Notebook",
            order=1,
        )
        Experiment.objects.filter(pk=experiment.pk).update(status=status)
        experiment.refresh_from_db()
        return experiment, variable, option

    def test_every_mutation_is_rejected_in_every_non_draft_state(self):
        for status in (
            ExperimentStatus.ACTIVE,
            ExperimentStatus.FINISHED,
            ExperimentStatus.CONSOLIDATED,
            ExperimentStatus.ARCHIVED,
        ):
            experiment, variable, option = self.create_configuration(status)
            operations = (
                lambda: create_variable(
                    experiment=experiment,
                    actor=self.researcher,
                    name="New variable",
                    description=None,
                    variable_type=VariableType.NUMERIC,
                    order=2,
                ),
                lambda: update_variable(
                    variable=variable,
                    actor=self.researcher,
                    name="Changed variable",
                    description=None,
                    variable_type=VariableType.MULTIPLE_CHOICE,
                    order=2,
                ),
                lambda: delete_variable(
                    variable=variable,
                    actor=self.researcher,
                ),
                lambda: create_variable_option(
                    variable=variable,
                    actor=self.researcher,
                    value="Phone",
                    order=2,
                ),
                lambda: update_variable_option(
                    option=option,
                    actor=self.researcher,
                    value="Changed option",
                    order=2,
                ),
                lambda: delete_variable_option(
                    option=option,
                    actor=self.researcher,
                ),
            )

            for operation in operations:
                with self.subTest(status=status, operation=operation):
                    with self.assertRaises(PermissionDenied):
                        operation()

            variable.refresh_from_db()
            option.refresh_from_db()
            self.assertEqual(variable.name, "Devices")
            self.assertEqual(variable.order, 1)
            self.assertEqual(option.value, "Notebook")
            self.assertEqual(option.order, 1)
            self.assertEqual(experiment.variables.count(), 1)
            self.assertEqual(variable.options.count(), 1)

    def test_services_use_specific_immutability_messages(self):
        experiment, variable, option = self.create_configuration(
            ExperimentStatus.FINISHED
        )

        with self.assertRaisesMessage(
            PermissionDenied,
            "Las variables solo pueden modificarse mientras el experimento está en borrador.",
        ):
            delete_variable(variable=variable, actor=self.researcher)
        with self.assertRaisesMessage(
            PermissionDenied,
            "Las opciones no pueden modificarse después de publicar el experimento.",
        ):
            delete_variable_option(option=option, actor=self.researcher)


class VariableAdminImmutabilityTests(TestCase):
    @classmethod
    def setUpTestData(cls):
        cls.admin = get_user_model().objects.create_superuser(
            email="multiple-admin@example.com",
            password="a-secure-test-password",
            first_name="Admin",
            last_name="User",
        )
        cls.researcher = get_user_model().objects.create_user(
            email="multiple-admin-owner@example.com",
            password="a-secure-test-password",
            first_name="Owner",
            last_name="Researcher",
        )
        cls.experiment = Experiment.objects.create(
            researcher=cls.researcher,
            name="Published admin experiment",
            description="Admin must not change variables.",
            status=ExperimentStatus.FINISHED,
            official_attempts=3,
            min_wait_time_ms=1000,
            max_wait_time_ms=2000,
        )
        cls.variable = Variable.objects.create(
            experiment=cls.experiment,
            name="Devices",
            type=VariableType.MULTIPLE_CHOICE,
            order=1,
        )
        cls.option = VariableOption.objects.create(
            variable=cls.variable,
            value="Notebook",
            order=1,
        )

    def setUp(self):
        self.client.force_login(self.admin)

    def test_direct_admin_change_urls_are_read_only_after_draft(self):
        variable_response = self.client.get(
            reverse(
                "admin:experiments_variable_change",
                args=[self.variable.pk],
            )
        )
        option_response = self.client.get(
            reverse(
                "admin:experiments_variableoption_change",
                args=[self.option.pk],
            )
        )

        self.assertEqual(variable_response.status_code, 200)
        self.assertEqual(option_response.status_code, 200)
        self.assertNotContains(variable_response, 'name="_save"')
        self.assertNotContains(option_response, 'name="_save"')

        self.client.post(
            reverse(
                "admin:experiments_variable_change",
                args=[self.variable.pk],
            ),
            {
                "experiment": self.experiment.pk,
                "name": "Manipulated change",
                "description": "",
                "type": VariableType.NUMERIC,
                "order": 2,
                "_save": "Save",
            },
        )
        self.variable.refresh_from_db()
        self.assertEqual(self.variable.name, "Devices")
        self.assertEqual(self.variable.order, 1)

    def test_manipulated_admin_post_cannot_add_variable_to_finished_experiment(self):
        response = self.client.post(
            reverse("admin:experiments_variable_add"),
            {
                "experiment": self.experiment.pk,
                "name": "Manipulated",
                "description": "",
                "type": VariableType.NUMERIC,
                "order": 2,
                "_save": "Save",
            },
        )

        self.assertEqual(response.status_code, 403)
        self.assertFalse(
            Variable.objects.filter(
                experiment=self.experiment,
                name="Manipulated",
            ).exists()
        )
