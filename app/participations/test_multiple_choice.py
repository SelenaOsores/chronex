"""Integration coverage for dynamic multiple-choice responses."""

import uuid

from django import forms
from django.contrib.auth import get_user_model
from django.core.exceptions import ValidationError
from django.test import TestCase
from django.urls import reverse

from core.choices import ExperimentStatus, VariableType
from experiments.models import Experiment, Variable, VariableOption

from .forms import ParticipationVariablesForm, variable_field_name
from .models import Participation, VariableResponse, VariableResponseOption
from .services import save_variable_responses
from .views import BROWSER_TOKEN_SESSION_KEY


class MultipleChoiceResponseTests(TestCase):
    @classmethod
    def setUpTestData(cls):
        researcher = get_user_model().objects.create_user(
            email="multiple-responses@example.com",
            password="a-secure-test-password",
            first_name="Response",
            last_name="Researcher",
        )
        cls.experiment = Experiment.objects.create(
            researcher=researcher,
            name="Multiple responses experiment",
            description="Collect several device choices.",
            status=ExperimentStatus.ACTIVE,
            practice_attempts=1,
            official_attempts=3,
            min_wait_time_ms=1000,
            max_wait_time_ms=2000,
        )
        cls.variable = Variable.objects.create(
            experiment=cls.experiment,
            name="Devices",
            description="Select every device you use.",
            type=VariableType.MULTIPLE_CHOICE,
            order=1,
        )
        cls.notebook = VariableOption.objects.create(
            variable=cls.variable,
            value="Notebook",
            order=1,
        )
        cls.phone = VariableOption.objects.create(
            variable=cls.variable,
            value="Phone",
            order=2,
        )
        cls.tablet = VariableOption.objects.create(
            variable=cls.variable,
            value="Tablet",
            order=3,
        )

    def setUp(self):
        self.browser_token = uuid.uuid4()
        self.participation = Participation.objects.create(
            experiment=self.experiment,
            browser_token=self.browser_token,
        )

    def field_name(self):
        return variable_field_name(self.variable)

    def set_browser_session(self):
        session = self.client.session
        session[BROWSER_TOKEN_SESSION_KEY] = str(self.browser_token)
        session.save()

    def test_form_uses_required_checkboxes_and_accepts_one_or_many(self):
        empty_form = ParticipationVariablesForm(self.participation)
        field = empty_form.fields[self.field_name()]
        self.assertIsInstance(field, forms.ModelMultipleChoiceField)
        self.assertIsInstance(field.widget, forms.CheckboxSelectMultiple)

        for selected in (
            [str(self.notebook.pk)],
            [str(self.notebook.pk), str(self.phone.pk)],
        ):
            with self.subTest(selected=selected):
                form = ParticipationVariablesForm(
                    self.participation,
                    {self.field_name(): selected},
                )
                self.assertTrue(form.is_valid(), form.errors)

    def test_form_requires_at_least_one_option(self):
        form = ParticipationVariablesForm(
            self.participation,
            {self.field_name(): []},
        )

        self.assertFalse(form.is_valid())
        self.assertEqual(
            form.errors[self.field_name()],
            ["Seleccioná al menos una opción."],
        )

    def test_duplicate_post_values_are_normalized_safely(self):
        form = ParticipationVariablesForm(
            self.participation,
            {self.field_name(): [str(self.phone.pk), str(self.phone.pk)]},
        )

        self.assertTrue(form.is_valid(), form.errors)
        self.assertEqual(list(form.cleaned_data[self.field_name()]), [self.phone])

    def test_service_saves_one_or_many_options_in_configured_order(self):
        for selected in (
            [self.notebook],
            [self.tablet, self.notebook],
        ):
            with self.subTest(selected=selected):
                responses = save_variable_responses(
                    self.participation,
                    {self.field_name(): selected},
                )
                self.assertEqual(len(responses), 1)
                self.assertEqual(
                    list(responses[0].selected_options.all()),
                    sorted(selected, key=lambda option: option.order),
                )

    def test_service_rejects_foreign_option_and_rolls_back_existing_response(self):
        original = save_variable_responses(
            self.participation,
            {self.field_name(): [self.notebook]},
        )[0]
        other_variable = Variable.objects.create(
            experiment=self.experiment,
            name="Other choices",
            type=VariableType.MULTIPLE_CHOICE,
            order=2,
        )
        foreign_option = VariableOption.objects.create(
            variable=other_variable,
            value="Foreign",
            order=1,
        )

        with self.assertRaises(ValidationError):
            save_variable_responses(
                self.participation,
                {self.field_name(): [foreign_option]},
            )

        persisted = VariableResponse.objects.get(
            participation=self.participation,
            variable=self.variable,
        )
        self.assertEqual(persisted.pk, original.pk)
        self.assertEqual(list(persisted.selected_options.all()), [self.notebook])

    def test_service_rejects_duplicate_option_objects_without_partial_write(self):
        with self.assertRaises(ValidationError):
            save_variable_responses(
                self.participation,
                {self.field_name(): [self.notebook, self.notebook]},
            )

        self.assertFalse(
            VariableResponse.objects.filter(
                participation=self.participation
            ).exists()
        )

    def test_normalized_selection_rejects_wrong_variable(self):
        response = VariableResponse.objects.create(
            participation=self.participation,
            variable=self.variable,
        )
        other_variable = Variable.objects.create(
            experiment=self.experiment,
            name="Other choices",
            type=VariableType.MULTIPLE_CHOICE,
            order=2,
        )
        foreign_option = VariableOption.objects.create(
            variable=other_variable,
            value="Foreign",
            order=1,
        )

        with self.assertRaises(ValidationError):
            VariableResponseOption.objects.create(
                response=response,
                option=foreign_option,
            )

    def test_public_form_renders_checkboxes_and_persists_multiple_values(self):
        self.set_browser_session()
        url = reverse(
            "participations:variables",
            kwargs={"pk": self.participation.pk},
        )

        get_response = self.client.get(url)
        self.assertEqual(get_response.status_code, 200)
        self.assertContains(get_response, 'type="checkbox"', count=3)
        markup = get_response.content.decode("utf-8")
        self.assertNotIn(f'<ul id="id_{self.field_name()}">', markup)
        for index in range(3):
            option_id = f"id_{self.field_name()}_{index}"
            self.assertIn(f'id="{option_id}"', markup)
            self.assertIn(f'for="{option_id}"', markup)
        self.assertLess(
            markup.index(f'id="id_{self.field_name()}_2"'),
            markup.index("Continuar"),
        )

        post_response = self.client.post(
            url,
            {
                self.field_name(): [
                    str(self.notebook.pk),
                    str(self.tablet.pk),
                ]
            },
        )

        self.assertRedirects(
            post_response,
            reverse(
                "participations:participation_ready",
                kwargs={"pk": self.participation.pk},
            ),
        )
        response = VariableResponse.objects.get(
            participation=self.participation,
            variable=self.variable,
        )
        self.assertEqual(
            list(response.selected_options.all()),
            [self.notebook, self.tablet],
        )

    def test_invalid_public_post_does_not_save_response(self):
        self.set_browser_session()
        response = self.client.post(
            reverse(
                "participations:variables",
                kwargs={"pk": self.participation.pk},
            ),
            {self.field_name(): []},
        )

        self.assertEqual(response.status_code, 200)
        self.assertContains(response, "Seleccioná al menos una opción.")
        markup = response.content.decode("utf-8")
        self.assertLess(
            markup.index("Seleccioná al menos una opción."),
            markup.index("Continuar"),
        )
        self.assertFalse(
            VariableResponse.objects.filter(
                participation=self.participation
            ).exists()
        )
