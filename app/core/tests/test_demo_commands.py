"""Tests for the reproducible demonstration management commands."""

from io import StringIO

from django.contrib.auth import get_user_model
from django.core.management import call_command
from django.core.management.base import CommandError
from django.test import TestCase, override_settings

from analysis.models import AnalysisResult
from analysis.services import build_variable_relationship_analysis
from core.choices import (
    ExperimentStatus,
    ParticipationStatus,
    UserRole,
    VariableType,
)
from core.demo_data import (
    DEMO_CORRELATIONS_NAME,
    DEMO_EMAIL,
    DEMO_EXPERIMENT_NAMES,
    DEMO_LIVE_NAME,
)
from experiments.models import Experiment, Variable
from participations.models import VariableResponse, VariableResponseOption
from reaction_test.models import AttemptPhase, ReactionAttempt


def run_seed(*args):
    output = StringIO()
    call_command("seed_demo_experiment", *args, stdout=output)
    return output.getvalue()


def get_mean_correlation(experiment, variable_name):
    relationships = build_variable_relationship_analysis(experiment)
    variable_result = next(
        item for item in relationships if item["variable_name"] == variable_name
    )
    return next(
        metric["coefficient"]
        for metric in variable_result["metrics"]
        if metric["metric"] == "mean_reaction_time_ms"
    )


@override_settings(DEBUG=True)
class SeedDemoExperimentCommandTests(TestCase):
    @classmethod
    def setUpTestData(cls):
        cls.output = run_seed()
        cls.researcher = get_user_model().objects.get(email=DEMO_EMAIL)
        cls.experiment = Experiment.objects.get(name=DEMO_CORRELATIONS_NAME)
        cls.live_experiment = Experiment.objects.get(name=DEMO_LIVE_NAME)

    def test_creates_reserved_researcher_and_two_experiments(self):
        self.assertEqual(self.researcher.first_name, "Demo")
        self.assertEqual(self.researcher.last_name, "Researcher")
        self.assertEqual(self.researcher.role, UserRole.RESEARCHER)
        self.assertTrue(self.researcher.check_password("DemoChronex123!"))
        self.assertEqual(
            Experiment.objects.filter(
                researcher=self.researcher,
                name__in=DEMO_EXPERIMENT_NAMES,
            ).count(),
            2,
        )
        self.assertIn("Demo creada correctamente", self.output)
        self.assertIn("Contraseña de desarrollo: DemoChronex123!", self.output)

    def test_correlations_experiment_has_twenty_completed_included_participations(self):
        participations = self.experiment.participations.all()
        self.assertEqual(self.experiment.status, ExperimentStatus.FINISHED)
        self.assertEqual(participations.count(), 20)
        self.assertEqual(
            participations.filter(status=ParticipationStatus.COMPLETED).count(),
            20,
        )
        self.assertEqual(participations.filter(included=True).count(), 20)

    def test_creates_exact_variables_and_options(self):
        variables = list(
            self.experiment.variables.order_by("order").values_list(
                "name", "type"
            )
        )
        self.assertEqual(
            variables,
            [
                ("Edad", VariableType.NUMERIC),
                ("Horas de sueño", VariableType.NUMERIC),
                ("Durmió bien", VariableType.BOOLEAN),
                ("Calidad del sueño", VariableType.SINGLE_CHOICE),
                ("Dispositivos utilizados", VariableType.MULTIPLE_CHOICE),
            ],
        )
        quality = self.experiment.variables.get(name="Calidad del sueño")
        devices = self.experiment.variables.get(name="Dispositivos utilizados")
        self.assertEqual(
            list(quality.options.values_list("value", flat=True)),
            ["Mala", "Regular", "Buena"],
        )
        self.assertEqual(
            list(devices.options.values_list("value", flat=True)),
            ["Notebook", "Teléfono", "Tablet"],
        )

    def test_multiple_choice_uses_normalized_multiple_selections(self):
        variable = self.experiment.variables.get(
            name="Dispositivos utilizados"
        )
        responses = VariableResponse.objects.filter(variable=variable)
        self.assertEqual(responses.count(), 20)
        self.assertTrue(
            responses.filter(option_selections__isnull=False)
            .annotate()
            .distinct()
            .exists()
        )
        self.assertTrue(
            any(
                response.option_selections.count() > 1
                for response in responses
            )
        )
        self.assertEqual(
            set(
                VariableResponseOption.objects.filter(
                    response__variable=variable
                ).values_list("option__value", flat=True)
            ),
            {"Notebook", "Teléfono", "Tablet"},
        )

    def test_official_and_practice_attempts_are_coherent(self):
        attempts = ReactionAttempt.objects.filter(
            participation__experiment=self.experiment
        )
        self.assertEqual(
            attempts.filter(phase=AttemptPhase.OFFICIAL).count(),
            100,
        )
        self.assertEqual(
            attempts.filter(phase=AttemptPhase.PRACTICE).count(),
            40,
        )
        self.assertEqual(attempts.filter(is_valid=True).count(), 140)
        self.assertEqual(
            attempts.filter(
                phase=AttemptPhase.OFFICIAL,
                correct=True,
            ).count(),
            76,
        )

    def test_practice_attempts_do_not_enter_individual_analysis(self):
        self.assertEqual(
            AnalysisResult.objects.filter(
                participation__experiment=self.experiment,
                total_attempts=5,
                valid_attempts=5,
            ).count(),
            20,
        )

    def test_numeric_relationships_have_expected_direction_and_strength(self):
        age = get_mean_correlation(self.experiment, "Edad")
        sleep = get_mean_correlation(self.experiment, "Horas de sueño")
        self.assertGreater(age, 0.5)
        self.assertLess(age, 0.85)
        self.assertLess(sleep, -0.4)
        self.assertGreater(sleep, -0.8)
        self.assertAlmostEqual(age, 0.7806581827)
        self.assertAlmostEqual(sleep, -0.6869019527)

    def test_boolean_and_single_choice_populate_all_expected_groups(self):
        relationships = {
            result["variable_name"]: result
            for result in build_variable_relationship_analysis(self.experiment)
        }
        boolean_groups = relationships["Durmió bien"]["groups"]
        self.assertTrue(all(group["sample_size"] > 0 for group in boolean_groups))
        quality_groups = relationships["Calidad del sueño"]["groups"]
        self.assertEqual(
            [group["label"] for group in quality_groups],
            ["Mala", "Regular", "Buena"],
        )
        self.assertTrue(all(group["sample_size"] > 0 for group in quality_groups))

    def test_multiple_choice_groups_are_non_exclusive_and_all_populated(self):
        result = next(
            item
            for item in build_variable_relationship_analysis(self.experiment)
            if item["variable_name"] == "Dispositivos utilizados"
        )
        self.assertTrue(result["non_exclusive"])
        self.assertTrue(all(group["sample_size"] > 0 for group in result["groups"]))
        self.assertGreater(
            sum(group["sample_size"] for group in result["groups"]),
            result["sample_size"],
        )

    def test_live_experiment_is_active_configured_and_empty(self):
        self.assertEqual(self.live_experiment.status, ExperimentStatus.ACTIVE)
        self.assertEqual(self.live_experiment.practice_attempts, 2)
        self.assertEqual(self.live_experiment.official_attempts, 5)
        self.assertEqual(
            list(
                self.live_experiment.variables.values_list(
                    "name", "type"
                )
            ),
            [
                ("Edad", VariableType.NUMERIC),
                ("Durmió bien", VariableType.BOOLEAN),
            ],
        )
        self.assertFalse(self.live_experiment.participations.exists())
        self.assertIn(
            f"/join/{self.live_experiment.public_token}/",
            self.output,
        )

    def test_second_execution_is_idempotent(self):
        before = {
            "experiments": Experiment.objects.filter(
                name__in=DEMO_EXPERIMENT_NAMES
            ).count(),
            "participations": self.experiment.participations.count(),
            "responses": VariableResponse.objects.filter(
                participation__experiment=self.experiment
            ).count(),
            "attempts": ReactionAttempt.objects.filter(
                participation__experiment=self.experiment
            ).count(),
        }

        output = run_seed()

        self.assertIn("La demo ya existe", output)
        self.assertEqual(
            before["experiments"],
            Experiment.objects.filter(name__in=DEMO_EXPERIMENT_NAMES).count(),
        )
        self.assertEqual(
            before["participations"],
            self.experiment.participations.count(),
        )
        self.assertEqual(
            before["responses"],
            VariableResponse.objects.filter(
                participation__experiment=self.experiment
            ).count(),
        )
        self.assertEqual(
            before["attempts"],
            ReactionAttempt.objects.filter(
                participation__experiment=self.experiment
            ).count(),
        )

    def test_reset_recreates_without_duplicates(self):
        previous_token = self.live_experiment.public_token

        output = run_seed("--reset")

        self.assertIn("Demo creada correctamente", output)
        self.assertEqual(
            Experiment.objects.filter(name__in=DEMO_EXPERIMENT_NAMES).count(),
            2,
        )
        regenerated = Experiment.objects.get(name=DEMO_CORRELATIONS_NAME)
        live = Experiment.objects.get(name=DEMO_LIVE_NAME)
        self.assertEqual(regenerated.participations.count(), 20)
        self.assertNotEqual(live.public_token, previous_token)


@override_settings(DEBUG=True)
class ClearDemoDataCommandTests(TestCase):
    def setUp(self):
        run_seed()

    def test_clear_removes_all_reserved_demo_data(self):
        output = StringIO()

        call_command("clear_demo_data", stdout=output)

        self.assertFalse(get_user_model().objects.filter(email=DEMO_EMAIL).exists())
        self.assertFalse(
            Experiment.objects.filter(name__in=DEMO_EXPERIMENT_NAMES).exists()
        )
        self.assertIn("Experimentos eliminados: 2", output.getvalue())
        self.assertIn("Participaciones eliminadas: 20", output.getvalue())
        self.assertIn("Intentos eliminados: 140", output.getvalue())
        self.assertIn("Respuestas eliminadas: 100", output.getvalue())

    def test_clear_does_not_delete_unmarked_data(self):
        real_user = get_user_model().objects.create_user(
            email="real-researcher@example.com",
            password="a-secure-test-password",
            first_name="Real",
            last_name="Researcher",
        )
        real_experiment = Experiment.objects.create(
            researcher=real_user,
            name="Real experiment",
            description="Must survive demo cleanup.",
            practice_attempts=1,
            official_attempts=5,
            min_wait_time_ms=1000,
            max_wait_time_ms=3000,
        )

        call_command("clear_demo_data", stdout=StringIO())

        self.assertTrue(get_user_model().objects.filter(pk=real_user.pk).exists())
        self.assertTrue(Experiment.objects.filter(pk=real_experiment.pk).exists())


class SeedDemoEnvironmentProtectionTests(TestCase):
    @override_settings(DEBUG=False)
    def test_debug_false_blocks_seed_without_force(self):
        with self.assertRaises(CommandError):
            run_seed()
        self.assertFalse(get_user_model().objects.filter(email=DEMO_EMAIL).exists())
        self.assertFalse(
            Experiment.objects.filter(name__in=DEMO_EXPERIMENT_NAMES).exists()
        )

    @override_settings(DEBUG=False)
    def test_force_explicitly_allows_seed_with_debug_false(self):
        output = run_seed("--force")
        self.assertIn("Demo creada correctamente", output)
        self.assertEqual(
            Experiment.objects.filter(name__in=DEMO_EXPERIMENT_NAMES).count(),
            2,
        )
