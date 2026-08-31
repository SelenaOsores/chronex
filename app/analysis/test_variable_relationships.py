"""Tests for participation-level variable relationship analysis."""

from datetime import timedelta

from django.contrib.auth import get_user_model
from django.test import TestCase
from django.utils import timezone

from core.choices import ExperimentStatus, ParticipationStatus, VariableType
from experiments.models import Experiment, Variable, VariableOption
from participations.models import Participation, VariableResponse
from participations.services import (
    exclude_participation_from_analysis,
    include_participation_in_analysis,
)

from .models import AnalysisResult
from .services import build_variable_relationship_analysis


class VariableRelationshipAnalysisTests(TestCase):
    """Exercise numeric and categorical analysis with controlled data."""

    @classmethod
    def setUpTestData(cls):
        cls.researcher = get_user_model().objects.create_user(
            email="relationship-analysis@example.com",
            password="a-secure-test-password",
            first_name="Relationship",
            last_name="Researcher",
        )

    def create_experiment(self, name="Relationship experiment"):
        return Experiment.objects.create(
            researcher=self.researcher,
            name=name,
            status=ExperimentStatus.ACTIVE,
            activation_date=timezone.now() - timedelta(days=1),
            practice_attempts=0,
            official_attempts=10,
            min_wait_time_ms=1000,
            max_wait_time_ms=3000,
        )

    def create_participation_result(
        self,
        experiment,
        *,
        mean_ms,
        median_ms=None,
        correct=8,
        valid=10,
        included=True,
    ):
        now = timezone.now()
        participation = Participation.objects.create(
            experiment=experiment,
            start_time=now - timedelta(minutes=1),
            end_time=now,
            status=ParticipationStatus.COMPLETED,
            included=included,
            exclusion_reason=None if included else "Excluded for test.",
        )
        AnalysisResult.objects.create(
            participation=participation,
            total_attempts=valid,
            valid_attempts=valid,
            correct_attempts=correct,
            incorrect_attempts=valid - correct,
            mean_reaction_time_ms=mean_ms,
            median_reaction_time_ms=(mean_ms if median_ms is None else median_ms),
            standard_deviation_ms=0,
            minimum_reaction_time_ms=int(mean_ms),
            maximum_reaction_time_ms=int(mean_ms),
        )
        return participation

    def test_numeric_variable_calculates_perfect_positive_and_negative_pearson(self):
        experiment = self.create_experiment()
        variable = Variable.objects.create(
            experiment=experiment,
            name="Edad",
            type=VariableType.NUMERIC,
            order=1,
        )
        participations = []
        for value in range(1, 11):
            participation = self.create_participation_result(
                experiment,
                mean_ms=value * 100,
                correct=value,
            )
            participations.append(participation)
            VariableResponse.objects.create(
                participation=participation,
                variable=variable,
                numeric_value=value,
            )

        result = build_variable_relationship_analysis(experiment)[0]
        mean_result = result["metrics"][0]
        self.assertEqual(mean_result["method"], "PEARSON")
        self.assertEqual(mean_result["sample_size"], 10)
        self.assertAlmostEqual(mean_result["coefficient"], 1.0)
        self.assertEqual(mean_result["direction"], "positiva")
        self.assertEqual(mean_result["strength"], "muy fuerte")

        for index, participation in enumerate(participations, start=1):
            analysis = participation.analysis_result
            analysis.mean_reaction_time_ms = (11 - index) * 100
            analysis.save()

        negative = build_variable_relationship_analysis(experiment)[0]["metrics"][0]
        self.assertAlmostEqual(negative["coefficient"], -1.0)
        self.assertEqual(negative["direction"], "negativa")

    def test_numeric_variable_handles_insufficient_missing_and_constant_values(self):
        experiment = self.create_experiment()
        variable = Variable.objects.create(
            experiment=experiment,
            name="Horas de sue\u00f1o",
            type=VariableType.NUMERIC,
            order=1,
        )
        for index in range(10):
            participation = self.create_participation_result(
                experiment,
                mean_ms=200 + index,
            )
            if index < 9:
                VariableResponse.objects.create(
                    participation=participation,
                    variable=variable,
                    numeric_value=7,
                )

        result = build_variable_relationship_analysis(experiment)[0]
        self.assertEqual(result["sample_size"], 9)
        self.assertEqual(result["metrics"][0]["status"], "INSUFFICIENT_DATA")
        self.assertIsNone(result["metrics"][0]["coefficient"])

        last_participation = Participation.objects.filter(
            experiment=experiment
        ).order_by("pk").last()
        VariableResponse.objects.create(
            participation=last_participation,
            variable=variable,
            numeric_value=7,
        )
        constant = build_variable_relationship_analysis(experiment)[0]
        self.assertEqual(constant["metrics"][0]["status"], "NO_VARIABILITY")
        self.assertNotIn("NaN", constant["metrics"][0]["interpretation"])

    def test_boolean_groups_have_known_counts_means_and_accuracy(self):
        experiment = self.create_experiment()
        variable = Variable.objects.create(
            experiment=experiment,
            name="Durmi\u00f3 bien",
            type=VariableType.BOOLEAN,
            order=1,
        )
        for answer, mean_ms, correct in (
            (True, 200, 10),
            (True, 300, 8),
            (False, 400, 5),
        ):
            participation = self.create_participation_result(
                experiment,
                mean_ms=mean_ms,
                correct=correct,
            )
            VariableResponse.objects.create(
                participation=participation,
                variable=variable,
                boolean_value=answer,
            )

        result = build_variable_relationship_analysis(experiment)[0]
        yes_group, no_group = result["groups"]
        self.assertEqual(yes_group["sample_size"], 2)
        self.assertEqual(yes_group["mean_reaction_time_ms"], 250)
        self.assertEqual(yes_group["accuracy"], 0.9)
        self.assertEqual(no_group["sample_size"], 1)
        self.assertEqual(no_group["mean_reaction_time_ms"], 400)
        self.assertEqual(no_group["accuracy"], 0.5)
        self.assertIn('"S\u00ed"', result["conclusion"])

    def test_single_choice_preserves_option_order_and_empty_categories(self):
        experiment = self.create_experiment()
        variable = Variable.objects.create(
            experiment=experiment,
            name="Calidad del sue\u00f1o",
            type=VariableType.SINGLE_CHOICE,
            order=1,
        )
        good = VariableOption.objects.create(variable=variable, value="Buena", order=2)
        bad = VariableOption.objects.create(variable=variable, value="Mala", order=1)
        VariableOption.objects.create(variable=variable, value="Excelente", order=3)
        for option, mean_ms in ((good, 200), (good, 300), (bad, 400)):
            participation = self.create_participation_result(
                experiment,
                mean_ms=mean_ms,
            )
            VariableResponse.objects.create(
                participation=participation,
                variable=variable,
                variable_option=option,
            )

        groups = build_variable_relationship_analysis(experiment)[0]["groups"]
        self.assertEqual([group["label"] for group in groups], ["Mala", "Buena", "Excelente"])
        self.assertEqual([group["sample_size"] for group in groups], [1, 2, 0])
        self.assertEqual(groups[1]["mean_reaction_time_ms"], 250)
        self.assertIsNone(groups[2]["accuracy"])

    def test_multiple_choice_allows_one_participation_in_multiple_groups(self):
        experiment = self.create_experiment()
        variable = Variable.objects.create(
            experiment=experiment,
            name="Dispositivos",
            type=VariableType.MULTIPLE_CHOICE,
            order=1,
        )
        notebook = VariableOption.objects.create(
            variable=variable, value="Notebook", order=1
        )
        tablet = VariableOption.objects.create(
            variable=variable, value="Tablet", order=2
        )
        phone = VariableOption.objects.create(
            variable=variable, value="Tel\u00e9fono", order=3
        )
        first = self.create_participation_result(experiment, mean_ms=200)
        second = self.create_participation_result(experiment, mean_ms=400)
        first_response = VariableResponse.objects.create(
            participation=first, variable=variable
        )
        first_response.selected_options.add(notebook, tablet)
        second_response = VariableResponse.objects.create(
            participation=second, variable=variable
        )
        second_response.selected_options.add(tablet)

        result = build_variable_relationship_analysis(experiment)[0]
        self.assertTrue(result["non_exclusive"])
        self.assertEqual(result["sample_size"], 2)
        self.assertEqual(
            [group["label"] for group in result["groups"]],
            ["Notebook", "Tablet", "Tel\u00e9fono"],
        )
        self.assertEqual(
            [group["sample_size"] for group in result["groups"]],
            [1, 2, 0],
        )
        self.assertEqual(result["groups"][1]["mean_reaction_time_ms"], 300)

    def test_exclusion_and_reinclusion_recalculate_current_analysis(self):
        experiment = self.create_experiment()
        variable = Variable.objects.create(
            experiment=experiment,
            name="Caf\u00e9",
            type=VariableType.BOOLEAN,
            order=1,
        )
        participation = self.create_participation_result(
            experiment,
            mean_ms=250,
        )
        VariableResponse.objects.create(
            participation=participation,
            variable=variable,
            boolean_value=True,
        )
        self.assertEqual(
            build_variable_relationship_analysis(experiment)[0]["sample_size"],
            1,
        )

        exclude_participation_from_analysis(
            experiment=experiment,
            participation=participation,
            actor=self.researcher,
        )
        self.assertEqual(
            build_variable_relationship_analysis(experiment)[0]["sample_size"],
            0,
        )

        include_participation_in_analysis(
            experiment=experiment,
            participation=participation,
            actor=self.researcher,
        )
        self.assertEqual(
            build_variable_relationship_analysis(experiment)[0]["sample_size"],
            1,
        )

