"""Tests for the public participation views."""

import uuid
from datetime import timedelta
from decimal import Decimal
from unittest.mock import patch

from django.contrib.auth import get_user_model
from django.test import TestCase
from django.urls import reverse
from django.utils import timezone

from audit.models import AuditAction, AuditEvent
from core.choices import ExperimentStatus, ParticipationStatus, VariableType
from experiments.models import Experiment, Variable, VariableOption

from .models import Participation, VariableResponse
from .views import BROWSER_TOKEN_SESSION_KEY

class ParticipationReadyFlowTests(TestCase):
    @classmethod
    def setUpTestData(cls):
        researcher = get_user_model().objects.create_user(
            email="ready-flow@example.com",
            password="a-secure-test-password",
            first_name="Ada",
            last_name="Lovelace",
        )
        cls.experiment = Experiment.objects.create(
            researcher=researcher,
            name="Ready flow experiment",
            status=ExperimentStatus.ACTIVE,
            practice_attempts=1,
            official_attempts=3,
            min_wait_time_ms=1000,
            max_wait_time_ms=3000,
        )
        cls.variable = Variable.objects.create(
            experiment=cls.experiment,
            name="Age",
            type=VariableType.NUMERIC,
            order=1,
        )
        cls.browser_token = uuid.uuid4()
        cls.participation = Participation.objects.create(
            experiment=cls.experiment,
            browser_token=cls.browser_token,
        )

    def set_browser_session(self):
        session = self.client.session
        session[BROWSER_TOKEN_SESSION_KEY] = str(self.browser_token)
        session.save()

    def ready_url(self):
        return reverse(
            "participations:participation_ready",
            kwargs={"pk": self.participation.pk},
        )

    def variables_url(self):
        return reverse(
            "participations:variables",
            kwargs={"pk": self.participation.pk},
        )

    def test_ready_redirects_when_variable_responses_are_missing(self):
        self.set_browser_session()

        response = self.client.get(self.ready_url())

        self.assertRedirects(response, self.variables_url())

    def test_ready_is_available_when_all_variables_are_answered(self):
        VariableResponse.objects.create(
            participation=self.participation,
            variable=self.variable,
            numeric_value=Decimal("25"),
        )
        self.set_browser_session()

        response = self.client.get(self.ready_url())

        self.assertEqual(response.status_code, 200)


class PublicExperimentViewTests(TestCase):
    @classmethod
    def setUpTestData(cls):
        researcher = get_user_model().objects.create_user(
            email="public-flow@example.com",
            password="a-secure-test-password",
            first_name="Annie",
            last_name="Easley",
        )
        cls.experiment = Experiment.objects.create(
            researcher=researcher,
            name="Public reaction experiment",
            description="A public experiment description.",
            status=ExperimentStatus.ACTIVE,
            activation_date=timezone.now() - timedelta(days=1),
            practice_attempts=2,
            official_attempts=5,
            min_wait_time_ms=1000,
            max_wait_time_ms=3000,
        )

    def public_url(self, experiment=None):
        experiment = experiment or self.experiment
        return reverse(
            "participations:public_experiment",
            kwargs={"public_token": experiment.public_token},
        )

    def set_browser_session(self, browser_token):
        session = self.client.session
        session[BROWSER_TOKEN_SESSION_KEY] = str(browser_token)
        session.save()

    def create_completed_participation(self, browser_token=None):
        now = timezone.now()
        return Participation.objects.create(
            experiment=self.experiment,
            browser_token=browser_token or uuid.uuid4(),
            start_time=now - timedelta(minutes=1),
            end_time=now,
            status=ParticipationStatus.COMPLETED,
            included=True,
        )

    def test_unknown_public_token_returns_404(self):
        url = reverse(
            "participations:public_experiment",
            kwargs={"public_token": uuid.uuid4()},
        )

        self.assertEqual(self.client.get(url).status_code, 404)

    def test_available_get_shows_experiment_without_creating_participation(self):
        response = self.client.get(self.public_url())

        self.assertEqual(response.status_code, 200)
        self.assertContains(response, self.experiment.name)
        self.assertContains(response, self.experiment.description)
        self.assertContains(response, "2")
        self.assertContains(response, "5")
        self.assertEqual(Participation.objects.count(), 0)

    def test_inactive_experiment_returns_403(self):
        self.experiment.status = ExperimentStatus.DRAFT
        self.experiment.save(update_fields=["status"])

        for method in (self.client.get, self.client.post):
            with self.subTest(method=method.__name__):
                response = method(self.public_url())

                self.assertEqual(response.status_code, 403)
                self.assertContains(
                    response,
                    "no está activo",
                    status_code=403,
                )

        self.assertFalse(Participation.objects.exists())
        self.assertFalse(AuditEvent.objects.exists())

    def test_not_started_experiment_returns_403(self):
        self.experiment.activation_date = timezone.now() + timedelta(days=1)
        self.experiment.save(update_fields=["activation_date"])

        response = self.client.get(self.public_url())

        self.assertEqual(response.status_code, 403)
        self.assertContains(response, "todavía no comenzó", status_code=403)

    def test_closed_experiment_returns_403(self):
        Experiment.objects.filter(pk=self.experiment.pk).update(
            closing_date=timezone.now() - timedelta(seconds=1)
        )

        response = self.client.get(self.public_url())

        self.assertEqual(response.status_code, 403)
        self.assertContains(response, "ha finalizado", status_code=403)

    def test_reached_limit_returns_403(self):
        self.experiment.participant_limit = 1
        self.experiment.save(update_fields=["participant_limit"])
        self.create_completed_participation()

        response = self.client.get(self.public_url())

        self.assertEqual(response.status_code, 403)
        self.assertContains(response, "cupo", status_code=403)

    def test_started_participation_consumes_limit_for_new_browser(self):
        self.experiment.participant_limit = 1
        self.experiment.save(update_fields=["participant_limit"])
        Participation.objects.create(
            experiment=self.experiment,
            browser_token=uuid.uuid4(),
        )

        response = self.client.get(self.public_url())

        self.assertEqual(response.status_code, 403)
        self.assertContains(response, "cupo", status_code=403)
        self.assertEqual(Participation.objects.count(), 1)

    def test_post_creates_incomplete_participation_and_redirects(self):
        response = self.client.post(self.public_url())

        participation = Participation.objects.get()
        self.assertEqual(participation.status, ParticipationStatus.INCOMPLETE)
        self.assertFalse(participation.included)
        self.assertEqual(
            response.url,
            reverse(
                "participations:variables",
                kwargs={"pk": participation.pk},
            ),
        )
        self.assertEqual(response.status_code, 302)

        stored_token = self.client.session[BROWSER_TOKEN_SESSION_KEY]
        self.assertEqual(uuid.UUID(stored_token), participation.browser_token)
        event = AuditEvent.objects.get(
            action=AuditAction.PARTICIPATION_STARTED
        )
        self.assertEqual(event.experiment, self.experiment)
        self.assertEqual(event.participation, participation)
        self.assertIsNone(event.actor)
        self.assertEqual(event.ip_address, "127.0.0.1")

    @patch("participations.views.start_participation")
    def test_post_uses_start_participation_service(self, start_mock):
        browser_token = uuid.uuid4()
        self.set_browser_session(browser_token)

        def create_participation(experiment, *, browser_token, request):
            return Participation.objects.create(
                experiment=experiment,
                browser_token=browser_token,
            )

        start_mock.side_effect = create_participation

        response = self.client.post(self.public_url())

        self.assertEqual(response.status_code, 302)
        start_mock.assert_called_once()
        called_experiment = start_mock.call_args.args[0]
        self.assertEqual(called_experiment.pk, self.experiment.pk)
        self.assertEqual(
            start_mock.call_args.kwargs["browser_token"],
            browser_token,
        )
        self.assertIsNotNone(start_mock.call_args.kwargs["request"])

    def test_post_reuses_latest_incomplete_participation(self):
        browser_token = uuid.uuid4()
        self.set_browser_session(browser_token)
        older = Participation.objects.create(
            experiment=self.experiment,
            browser_token=browser_token,
            start_time=timezone.now() - timedelta(minutes=2),
        )
        latest = Participation.objects.create(
            experiment=self.experiment,
            browser_token=browser_token,
            start_time=timezone.now() - timedelta(minutes=1),
        )

        response = self.client.post(self.public_url())

        self.assertEqual(Participation.objects.count(), 2)
        self.assertNotEqual(older.pk, latest.pk)
        self.assertRedirects(
            response,
            reverse(
                "participations:variables",
                kwargs={"pk": latest.pk},
            ),
        )

    def test_post_does_not_duplicate_an_incomplete_participation(self):
        browser_token = uuid.uuid4()
        self.set_browser_session(browser_token)
        Participation.objects.create(
            experiment=self.experiment,
            browser_token=browser_token,
        )

        self.client.post(self.public_url())

        self.assertEqual(
            Participation.objects.filter(
                experiment=self.experiment,
                browser_token=browser_token,
                status=ParticipationStatus.INCOMPLETE,
            ).count(),
            1,
        )

    def test_repeated_post_does_not_duplicate_started_audit(self):
        first_response = self.client.post(self.public_url())
        participation = Participation.objects.get()

        second_response = self.client.post(self.public_url())

        self.assertEqual(first_response.status_code, 302)
        self.assertEqual(second_response.status_code, 302)
        self.assertEqual(Participation.objects.count(), 1)
        self.assertEqual(
            AuditEvent.objects.filter(
                action=AuditAction.PARTICIPATION_STARTED,
                participation=participation,
            ).count(),
            1,
        )

    def test_started_participation_can_resume_after_availability_closes(self):
        restrictions = (
            {
                "name": "expired",
                "closing_date": timezone.now() - timedelta(seconds=1),
            },
            {
                "name": "limit reached",
                "participant_limit": 1,
            },
            {
                "name": "finished",
                "status": ExperimentStatus.FINISHED,
            },
        )

        for index, restriction in enumerate(restrictions, start=1):
            with self.subTest(restriction=restriction["name"]):
                experiment = Experiment.objects.create(
                    researcher=self.experiment.researcher,
                    name=f"Resumable experiment {index}",
                    description="An already started participation may resume.",
                    status=ExperimentStatus.ACTIVE,
                    activation_date=timezone.now() - timedelta(days=1),
                    practice_attempts=2,
                    official_attempts=5,
                    min_wait_time_ms=1000,
                    max_wait_time_ms=3000,
                )
                browser_token = uuid.uuid4()
                participation = Participation.objects.create(
                    experiment=experiment,
                    browser_token=browser_token,
                )
                update_values = {
                    key: value
                    for key, value in restriction.items()
                    if key != "name"
                }
                Experiment.objects.filter(pk=experiment.pk).update(
                    **update_values
                )
                self.set_browser_session(browser_token)

                get_response = self.client.get(self.public_url(experiment))
                post_response = self.client.post(
                    self.public_url(experiment)
                )

                self.assertEqual(get_response.status_code, 200)
                self.assertContains(
                    get_response,
                    "Continuar experimento",
                )
                self.assertRedirects(
                    post_response,
                    reverse(
                        "participations:variables",
                        kwargs={"pk": participation.pk},
                    ),
                )
                self.assertEqual(
                    Participation.objects.filter(
                        experiment=experiment
                    ).count(),
                    1,
                )

    def test_post_blocks_browser_that_already_completed(self):
        browser_token = uuid.uuid4()
        self.set_browser_session(browser_token)
        self.create_completed_participation(browser_token)

        response = self.client.post(self.public_url())

        self.assertEqual(response.status_code, 403)
        self.assertContains(response, "Ya completaste", status_code=403)
        self.assertEqual(Participation.objects.count(), 1)

    @patch("participations.views.get_experiment_unavailability_reason")
    def test_post_rechecks_availability_after_lock(self, availability_mock):
        availability_mock.side_effect = [None, "CLOSED"]

        response = self.client.post(self.public_url())

        self.assertEqual(response.status_code, 403)
        self.assertEqual(availability_mock.call_count, 2)
        self.assertFalse(Participation.objects.exists())


class ParticipationReadyViewTests(TestCase):
    @classmethod
    def setUpTestData(cls):
        researcher = get_user_model().objects.create_user(
            email="ready-view@example.com",
            password="a-secure-test-password",
            first_name="Frances",
            last_name="Allen",
        )
        experiment = Experiment.objects.create(
            researcher=researcher,
            name="Ready view experiment",
            status=ExperimentStatus.ACTIVE,
            practice_attempts=1,
            official_attempts=3,
            min_wait_time_ms=1000,
            max_wait_time_ms=3000,
        )
        cls.browser_token = uuid.uuid4()
        cls.participation = Participation.objects.create(
            experiment=experiment,
            browser_token=cls.browser_token,
        )

    def ready_url(self):
        return reverse(
            "participations:participation_ready",
            kwargs={"pk": self.participation.pk},
        )

    def set_browser_session(self, browser_token):
        session = self.client.session
        session[BROWSER_TOKEN_SESSION_KEY] = str(browser_token)
        session.save()

    def test_owner_browser_can_access_ready_page(self):
        self.set_browser_session(self.browser_token)

        response = self.client.get(self.ready_url())

        self.assertEqual(response.status_code, 200)
        self.assertContains(response, "La participación está lista")

    def test_other_browser_receives_404(self):
        self.set_browser_session(uuid.uuid4())

        self.assertEqual(self.client.get(self.ready_url()).status_code, 404)

    def test_missing_browser_session_receives_404(self):
        self.assertEqual(self.client.get(self.ready_url()).status_code, 404)


class ParticipationVariablesViewTests(TestCase):
    
    def test_completed_participation_cannot_access_variables_get(self):
        self.participation.status = ParticipationStatus.COMPLETED
        self.participation.end_time = timezone.now()
        self.participation.included = True
        self.participation.save()

        self.set_browser_session(self.browser_token)

        response = self.client.get(self.variables_url())

        self.assertEqual(response.status_code, 404)
    def test_completed_participation_cannot_submit_variables(self):
        self.participation.status = ParticipationStatus.COMPLETED
        self.participation.end_time = timezone.now()
        self.participation.included = True
        self.participation.save()

        self.set_browser_session(self.browser_token)

        response = self.client.post(
            self.variables_url(),
            self.valid_form_data(),
        )

        self.assertEqual(response.status_code, 404)
        self.assertFalse(
            VariableResponse.objects.filter(
                participation=self.participation
            ).exists()
        )
    @classmethod
    def setUpTestData(cls):
        researcher = get_user_model().objects.create_user(
            email="variables-view@example.com",
            password="a-secure-test-password",
            first_name="Betty",
            last_name="Holberton",
        )
        cls.experiment = Experiment.objects.create(
            researcher=researcher,
            name="Dynamic variables experiment",
            status=ExperimentStatus.ACTIVE,
            practice_attempts=2,
            official_attempts=5,
            min_wait_time_ms=1000,
            max_wait_time_ms=3000,
        )
        cls.numeric_variable = Variable.objects.create(
            experiment=cls.experiment,
            name="Sleep hours",
            description="Hours slept last night.",
            type=VariableType.NUMERIC,
            order=1,
        )
        cls.boolean_variable = Variable.objects.create(
            experiment=cls.experiment,
            name="Drank coffee",
            description="Whether coffee was consumed today.",
            type=VariableType.BOOLEAN,
            order=2,
        )
        cls.choice_variable = Variable.objects.create(
            experiment=cls.experiment,
            name="Dominant hand",
            description="Hand used for the test.",
            type=VariableType.SINGLE_CHOICE,
            order=3,
        )
        cls.right_option = VariableOption.objects.create(
            variable=cls.choice_variable,
            value="Right",
            order=1,
        )
        cls.left_option = VariableOption.objects.create(
            variable=cls.choice_variable,
            value="Left",
            order=2,
        )
        cls.browser_token = uuid.uuid4()
        cls.participation = Participation.objects.create(
            experiment=cls.experiment,
            browser_token=cls.browser_token,
        )

    def variables_url(self):
        return reverse(
            "participations:variables",
            kwargs={"pk": self.participation.pk},
        )

    def ready_url(self):
        return reverse(
            "participations:participation_ready",
            kwargs={"pk": self.participation.pk},
        )

    def set_browser_session(self, browser_token):
        session = self.client.session
        session[BROWSER_TOKEN_SESSION_KEY] = str(browser_token)
        session.save()

    def valid_form_data(self, **overrides):
        values = {
            f"variable_{self.numeric_variable.pk}": "7.50",
            f"variable_{self.boolean_variable.pk}": "false",
            f"variable_{self.choice_variable.pk}": str(self.right_option.pk),
        }
        values.update(overrides)
        return values

    def test_owner_can_access_and_see_all_variables(self):
        self.set_browser_session(self.browser_token)

        response = self.client.get(self.variables_url())

        self.assertEqual(response.status_code, 200)
        self.assertContains(response, self.experiment.name)
        self.assertContains(response, self.numeric_variable.name)
        self.assertContains(response, self.boolean_variable.name)
        self.assertContains(response, self.choice_variable.name)
        self.assertContains(response, self.numeric_variable.description)
        self.assertContains(response, 'type="radio"', count=2)
        markup = response.content.decode("utf-8")
        for index in range(2):
            option_id = f"id_variable_{self.choice_variable.pk}_{index}"
            self.assertIn(f'id="{option_id}"', markup)
            self.assertIn(f'for="{option_id}"', markup)

    def test_other_browser_receives_404_on_get(self):
        self.set_browser_session(uuid.uuid4())

        self.assertEqual(self.client.get(self.variables_url()).status_code, 404)

    def test_missing_browser_session_receives_404_on_get(self):
        self.assertEqual(self.client.get(self.variables_url()).status_code, 404)

    def test_valid_post_saves_responses_and_redirects(self):
        self.set_browser_session(self.browser_token)

        response = self.client.post(
            self.variables_url(),
            self.valid_form_data(),
        )

        self.assertRedirects(response, self.ready_url())
        responses = VariableResponse.objects.filter(
            participation=self.participation
        )
        self.assertEqual(responses.count(), 3)
        self.assertEqual(
            responses.get(variable=self.numeric_variable).numeric_value,
            Decimal("7.50"),
        )
        self.assertIs(
            responses.get(variable=self.boolean_variable).boolean_value,
            False,
        )
        self.assertEqual(
            responses.get(variable=self.choice_variable).variable_option,
            self.right_option,
        )

    def test_repeated_valid_post_replaces_without_duplicates(self):
        self.set_browser_session(self.browser_token)
        self.client.post(self.variables_url(), self.valid_form_data())

        response = self.client.post(
            self.variables_url(),
            self.valid_form_data(
                **{f"variable_{self.numeric_variable.pk}": "8.25"}
            ),
        )

        self.assertRedirects(response, self.ready_url())
        responses = VariableResponse.objects.filter(
            participation=self.participation
        )
        self.assertEqual(responses.count(), 3)
        self.assertEqual(
            responses.get(variable=self.numeric_variable).numeric_value,
            Decimal("8.25"),
        )

    def test_invalid_post_does_not_save_partial_responses(self):
        self.set_browser_session(self.browser_token)
        invalid_data = self.valid_form_data()
        invalid_data.pop(f"variable_{self.boolean_variable.pk}")

        response = self.client.post(self.variables_url(), invalid_data)

        self.assertEqual(response.status_code, 200)
        self.assertContains(response, "Este campo es obligatorio")
        self.assertFalse(
            VariableResponse.objects.filter(
                participation=self.participation
            ).exists()
        )

    def test_other_browser_receives_404_on_post(self):
        self.set_browser_session(uuid.uuid4())

        response = self.client.post(
            self.variables_url(),
            self.valid_form_data(),
        )

        self.assertEqual(response.status_code, 404)
        self.assertFalse(VariableResponse.objects.exists())
