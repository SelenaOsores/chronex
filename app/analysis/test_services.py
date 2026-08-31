"""Tests for individual analysis calculation services."""

from datetime import timedelta

from django.contrib.auth import get_user_model
from django.test import TestCase
from django.utils import timezone

from experiments.models import Experiment
from participations.models import Participation
from reaction_test.models import AttemptPhase, ReactionAttempt

from .models import AnalysisResult
from .services import build_experiment_results, calculate_analysis_result


class CalculateAnalysisResultTests(TestCase):
    @classmethod
    def setUpTestData(cls):
        researcher = get_user_model().objects.create_user(
            email="analysis-service@example.com",
            password="a-secure-test-password",
            first_name="Annie",
            last_name="Easley",
        )
        cls.experiment = Experiment.objects.create(
            researcher=researcher,
            name="Analysis service test",
            description="Experiment used to test analysis calculations.",
            practice_attempts=2,
            official_attempts=5,
            min_wait_time_ms=1000,
            max_wait_time_ms=3000,
        )

    def create_participation(self):
        return Participation.objects.create(experiment=self.experiment)

    def create_attempt(
        self,
        participation,
        reaction_time_ms,
        *,
        phase=AttemptPhase.OFFICIAL,
        is_valid=True,
        correct=True,
    ):
        started_at = timezone.now()
        stimulus_number = participation.reaction_attempts.count() + 1
        return ReactionAttempt.objects.create(
            participation=participation,
            stimulus_number=stimulus_number,
            expected_response="SPACE",
            participant_response="SPACE" if correct else "ENTER",
            reaction_time_ms=reaction_time_ms,
            correct=correct,
            started_at=started_at,
            responded_at=started_at + timedelta(milliseconds=reaction_time_ms),
            phase=phase,
            is_valid=is_valid,
        )

    def test_participation_without_attempts(self):
        participation = self.create_participation()

        result = calculate_analysis_result(participation)

        self.assertEqual(result.total_attempts, 0)
        self.assertEqual(result.valid_attempts, 0)
        self.assertEqual(result.correct_attempts, 0)
        self.assertEqual(result.incorrect_attempts, 0)
        self.assertIsNone(result.mean_reaction_time_ms)
        self.assertIsNone(result.median_reaction_time_ms)
        self.assertIsNone(result.standard_deviation_ms)
        self.assertIsNone(result.minimum_reaction_time_ms)
        self.assertIsNone(result.maximum_reaction_time_ms)

    def test_single_valid_attempt_uses_zero_standard_deviation(self):
        participation = self.create_participation()
        self.create_attempt(participation, 240)

        result = calculate_analysis_result(participation)

        self.assertEqual(result.mean_reaction_time_ms, 240)
        self.assertEqual(result.median_reaction_time_ms, 240)
        self.assertEqual(result.standard_deviation_ms, 0)
        self.assertEqual(result.minimum_reaction_time_ms, 240)
        self.assertEqual(result.maximum_reaction_time_ms, 240)

    def test_multiple_valid_attempts_calculate_correct_statistics(self):
        participation = self.create_participation()
        for reaction_time in (100, 200, 300):
            self.create_attempt(participation, reaction_time)

        result = calculate_analysis_result(participation)

        self.assertEqual(result.mean_reaction_time_ms, 200)
        self.assertEqual(result.median_reaction_time_ms, 200)
        self.assertEqual(result.standard_deviation_ms, 100)
        self.assertEqual(result.minimum_reaction_time_ms, 100)
        self.assertEqual(result.maximum_reaction_time_ms, 300)

    def test_practice_attempts_are_completely_ignored(self):
        participation = self.create_participation()
        self.create_attempt(
            participation,
            1000,
            phase=AttemptPhase.PRACTICE,
            correct=False,
        )
        self.create_attempt(participation, 250)

        result = calculate_analysis_result(participation)

        self.assertEqual(result.total_attempts, 1)
        self.assertEqual(result.valid_attempts, 1)
        self.assertEqual(result.correct_attempts, 1)
        self.assertEqual(result.incorrect_attempts, 0)
        self.assertEqual(result.mean_reaction_time_ms, 250)

    def test_invalid_official_attempts_only_affect_total_count(self):
        participation = self.create_participation()
        self.create_attempt(participation, 200, correct=True)
        self.create_attempt(
            participation,
            900,
            is_valid=False,
            correct=False,
        )

        result = calculate_analysis_result(participation)

        self.assertEqual(result.total_attempts, 2)
        self.assertEqual(result.valid_attempts, 1)
        self.assertEqual(result.correct_attempts, 1)
        self.assertEqual(result.incorrect_attempts, 0)
        self.assertEqual(result.mean_reaction_time_ms, 200)

    def test_counts_include_only_valid_official_outcomes(self):
        participation = self.create_participation()
        self.create_attempt(participation, 200, correct=True)
        self.create_attempt(participation, 220, correct=True)
        self.create_attempt(participation, 240, correct=False)
        self.create_attempt(participation, 800, is_valid=False, correct=True)
        self.create_attempt(participation, 900, is_valid=False, correct=False)
        self.create_attempt(
            participation,
            1000,
            phase=AttemptPhase.PRACTICE,
            correct=False,
        )

        result = calculate_analysis_result(participation)

        self.assertEqual(result.total_attempts, 5)
        self.assertEqual(result.valid_attempts, 3)
        self.assertEqual(result.correct_attempts, 2)
        self.assertEqual(result.incorrect_attempts, 1)

    def test_existing_result_is_updated_without_duplication(self):
        participation = self.create_participation()
        self.create_attempt(participation, 200)
        first_result = calculate_analysis_result(participation)

        self.create_attempt(participation, 300, correct=False)
        updated_result = calculate_analysis_result(participation)

        self.assertEqual(updated_result.pk, first_result.pk)
        self.assertEqual(updated_result.total_attempts, 2)
        self.assertEqual(updated_result.valid_attempts, 2)
        self.assertEqual(updated_result.correct_attempts, 1)
        self.assertEqual(updated_result.incorrect_attempts, 1)
        self.assertEqual(updated_result.mean_reaction_time_ms, 250)
        self.assertEqual(
            AnalysisResult.objects.filter(participation=participation).count(),
            1,
        )


class BuildExperimentResultsQueryTests(TestCase):
    """Ensure the results reader does not issue one query per row."""

    @classmethod
    def setUpTestData(cls):
        researcher = get_user_model().objects.create_user(
            email="analysis-reader@example.com",
            password="a-secure-test-password",
            first_name="Analysis",
            last_name="Reader",
        )
        cls.experiment = Experiment.objects.create(
            researcher=researcher,
            name="Efficient analysis reader",
            practice_attempts=0,
            official_attempts=1,
            min_wait_time_ms=1000,
            max_wait_time_ms=3000,
        )
        now = timezone.now()
        for index in range(4):
            participation = Participation.objects.create(
                experiment=cls.experiment,
                start_time=now - timedelta(minutes=1),
                end_time=now,
                status="COMPLETED",
                included=True,
            )
            AnalysisResult.objects.create(
                participation=participation,
                total_attempts=1,
                valid_attempts=1,
                correct_attempts=1,
                incorrect_attempts=0,
                mean_reaction_time_ms=200 + index,
                median_reaction_time_ms=200 + index,
                standard_deviation_ms=0,
                minimum_reaction_time_ms=200 + index,
                maximum_reaction_time_ms=200 + index,
            )

    def test_query_count_stays_constant_when_reading_rows(self):
        with self.assertNumQueries(2):
            results = build_experiment_results(self.experiment)
            self.assertEqual(len(results["participation_rows"]), 4)
