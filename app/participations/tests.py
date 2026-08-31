import uuid
from datetime import timedelta
from decimal import Decimal

from django.contrib.admin.sites import site
from django.contrib.auth import get_user_model
from django.core.exceptions import ValidationError
from django.db import IntegrityError, transaction
from django.test import TestCase
from django.utils import timezone

from core.choices import ParticipationStatus, VariableType
from experiments.models import Experiment, Variable, VariableOption

from .models import Participation, VariableResponse


class ParticipationModelTests(TestCase):
    @classmethod
    def setUpTestData(cls):
        researcher = get_user_model().objects.create_user(
            email="participations@example.com",
            password="a-secure-test-password",
            first_name="Katherine",
            last_name="Johnson",
        )
        cls.experiment = Experiment.objects.create(
            researcher=researcher,
            name="Participation model test",
            description="Experiment used by participation tests.",
            practice_attempts=2,
            official_attempts=5,
            min_wait_time_ms=1000,
            max_wait_time_ms=3000,
        )
        cls.numeric_variable = Variable.objects.create(
            experiment=cls.experiment,
            name="Sleep hours",
            type=VariableType.NUMERIC,
            order=1,
        )
        cls.boolean_variable = Variable.objects.create(
            experiment=cls.experiment,
            name="Drank coffee",
            type=VariableType.BOOLEAN,
            order=2,
        )
        cls.choice_variable = Variable.objects.create(
            experiment=cls.experiment,
            name="Coffee frequency",
            type=VariableType.SINGLE_CHOICE,
            order=3,
        )
        cls.daily_option = VariableOption.objects.create(
            variable=cls.choice_variable,
            value="Daily",
            order=1,
        )

    def completed_participation(self, **overrides):
        now = timezone.now()
        values = {
            "experiment": self.experiment,
            "start_time": now,
            "end_time": now + timedelta(minutes=2),
            "status": ParticipationStatus.COMPLETED,
            "included": True,
        }
        values.update(overrides)
        return Participation.objects.create(**values)

    def test_incomplete_participation_defaults_and_user_relationship(self):
        participation = Participation.objects.create(experiment=self.experiment)

        self.assertEqual(participation.status, ParticipationStatus.INCOMPLETE)
        self.assertFalse(participation.included)
        self.assertEqual(
            participation.experiment.researcher.email,
            "participations@example.com",
        )
        self.assertIn("Participation #", str(participation))

    def test_completed_participation_requires_end_time(self):
        participation = Participation(
            experiment=self.experiment,
            status=ParticipationStatus.COMPLETED,
            included=True,
        )

        with self.assertRaises(ValidationError):
            participation.save()

    def test_completed_excluded_participation_requires_reason(self):
        now = timezone.now()
        participation = Participation(
            experiment=self.experiment,
            start_time=now,
            end_time=now + timedelta(minutes=1),
            status=ParticipationStatus.COMPLETED,
            included=False,
        )

        with self.assertRaises(ValidationError):
            participation.save()

        participation.exclusion_reason = "Participant did not follow instructions."
        participation.save()
        self.assertFalse(participation.included)

    def test_included_participation_cannot_have_exclusion_reason(self):
        with self.assertRaises(ValidationError):
            self.completed_participation(exclusion_reason="Should not be present.")

    def test_incomplete_participation_cannot_be_included(self):
        participation = Participation(experiment=self.experiment, included=True)

        with self.assertRaises(ValidationError):
            participation.save()

    def test_incomplete_participation_cannot_have_exclusion_reason(self):
        participation = Participation(
            experiment=self.experiment,
            exclusion_reason="Not applicable to incomplete participation.",
        )

        with self.assertRaises(ValidationError):
            participation.save()

    def test_end_time_cannot_precede_start_time(self):
        start_time = timezone.now()
        participation = Participation(
            experiment=self.experiment,
            start_time=start_time,
            end_time=start_time - timedelta(seconds=1),
        )

        with self.assertRaises(ValidationError):
            participation.save()

    def test_database_constraints_protect_lifecycle_rules(self):
        participation = Participation.objects.create(experiment=self.experiment)

        with self.assertRaises(IntegrityError), transaction.atomic():
            Participation.objects.filter(pk=participation.pk).update(included=True)

        with self.assertRaises(IntegrityError), transaction.atomic():
            Participation.objects.filter(pk=participation.pk).update(
                end_time=participation.start_time - timedelta(seconds=1)
            )

    def test_browser_may_restart_incomplete_but_complete_only_once(self):
        browser_token = uuid.uuid4()
        Participation.objects.create(
            experiment=self.experiment,
            browser_token=browser_token,
        )
        Participation.objects.create(
            experiment=self.experiment,
            browser_token=browser_token,
        )
        self.completed_participation(browser_token=browser_token)

        with self.assertRaises(ValidationError):
            self.completed_participation(browser_token=browser_token)

    def test_typed_variable_responses(self):
        participation = Participation.objects.create(experiment=self.experiment)
        numeric_response = VariableResponse.objects.create(
            participation=participation,
            variable=self.numeric_variable,
            numeric_value=Decimal("7.50"),
        )
        boolean_response = VariableResponse.objects.create(
            participation=participation,
            variable=self.boolean_variable,
            boolean_value=False,
        )
        option_response = VariableResponse.objects.create(
            participation=participation,
            variable=self.choice_variable,
            variable_option=self.daily_option,
        )

        self.assertEqual(numeric_response.numeric_value, Decimal("7.50"))
        self.assertIs(boolean_response.boolean_value, False)
        self.assertEqual(option_response.variable_option, self.daily_option)

    def test_response_rejects_wrong_type_and_other_experiment(self):
        participation = Participation.objects.create(experiment=self.experiment)
        wrong_type = VariableResponse(
            participation=participation,
            variable=self.numeric_variable,
            boolean_value=True,
        )
        with self.assertRaises(ValidationError):
            wrong_type.save()

        other_experiment = Experiment.objects.create(
            researcher=self.experiment.researcher,
            name="Other experiment",
            official_attempts=5,
            min_wait_time_ms=1000,
            max_wait_time_ms=2000,
        )
        other_variable = Variable.objects.create(
            experiment=other_experiment,
            name="Age",
            type=VariableType.NUMERIC,
            order=1,
        )
        wrong_experiment = VariableResponse(
            participation=participation,
            variable=other_variable,
            numeric_value=Decimal("25"),
        )
        with self.assertRaises(ValidationError):
            wrong_experiment.save()

    def test_one_response_per_variable(self):
        participation = Participation.objects.create(experiment=self.experiment)
        VariableResponse.objects.create(
            participation=participation,
            variable=self.boolean_variable,
            boolean_value=True,
        )

        with self.assertRaises(ValidationError):
            VariableResponse.objects.create(
                participation=participation,
                variable=self.boolean_variable,
                boolean_value=False,
            )

    def test_models_are_registered_in_admin(self):
        self.assertIn(Participation, site._registry)
        self.assertIn(VariableResponse, site._registry)
