"""Unit tests for individual participation analysis results."""

from django.contrib.admin.sites import site
from django.contrib.auth import get_user_model
from django.core.exceptions import ValidationError
from django.db import IntegrityError, transaction
from django.test import TestCase
from experiments.models import Experiment
from participations.models import Participation

from .models import AnalysisResult


class AnalysisResultModelTests(TestCase):
    @classmethod
    def setUpTestData(cls):
        researcher = get_user_model().objects.create_user(
            email="analysis@example.com",
            password="a-secure-test-password",
            first_name="Mary",
            last_name="Jackson",
        )
        cls.experiment = Experiment.objects.create(
            researcher=researcher,
            name="Analysis result test",
            description="Experiment used to test individual analysis results.",
            practice_attempts=2,
            official_attempts=5,
            min_wait_time_ms=1000,
            max_wait_time_ms=3000,
        )

    def create_participation(self):
        return Participation.objects.create(experiment=self.experiment)

    def valid_result_values(self, **overrides):
        values = {
            "participation": self.create_participation(),
            "total_attempts": 5,
            "valid_attempts": 4,
            "correct_attempts": 3,
            "incorrect_attempts": 1,
            "mean_reaction_time_ms": 251.5,
            "median_reaction_time_ms": 247.0,
            "standard_deviation_ms": 18.75,
            "minimum_reaction_time_ms": 220,
            "maximum_reaction_time_ms": 290,
        }
        values.update(overrides)
        return values

    def test_valid_result_with_valid_attempts(self):
        result = AnalysisResult.objects.create(**self.valid_result_values())

        self.assertEqual(result.valid_attempts, 4)
        self.assertEqual(
            str(result),
            f"Analysis for Participation #{result.participation_id}",
        )
        self.assertIsNotNone(result.calculated_at)

    def test_valid_result_without_valid_attempts(self):
        result = AnalysisResult.objects.create(
            participation=self.create_participation(),
            total_attempts=3,
            valid_attempts=0,
            correct_attempts=0,
            incorrect_attempts=0,
        )

        self.assertIsNone(result.mean_reaction_time_ms)
        self.assertIsNone(result.median_reaction_time_ms)
        self.assertIsNone(result.standard_deviation_ms)
        self.assertIsNone(result.minimum_reaction_time_ms)
        self.assertIsNone(result.maximum_reaction_time_ms)

    def test_one_to_one_participation_relationship(self):
        result = AnalysisResult.objects.create(**self.valid_result_values())

        self.assertEqual(result.participation.analysis_result, result)
        with self.assertRaises(ValidationError):
            AnalysisResult.objects.create(
                **self.valid_result_values(participation=result.participation)
            )

    def test_valid_attempts_cannot_exceed_total(self):
        with self.assertRaises(ValidationError):
            AnalysisResult.objects.create(
                **self.valid_result_values(
                    total_attempts=3,
                    valid_attempts=4,
                )
            )

    def test_attempt_outcomes_must_equal_valid_attempts(self):
        with self.assertRaises(ValidationError):
            AnalysisResult.objects.create(
                **self.valid_result_values(
                    correct_attempts=1,
                    incorrect_attempts=1,
                )
            )

    def test_minimum_cannot_exceed_maximum(self):
        with self.assertRaises(ValidationError):
            AnalysisResult.objects.create(
                **self.valid_result_values(
                    minimum_reaction_time_ms=300,
                    maximum_reaction_time_ms=200,
                )
            )

    def test_statistics_cannot_be_negative(self):
        statistic_fields = (
            "mean_reaction_time_ms",
            "median_reaction_time_ms",
            "standard_deviation_ms",
            "minimum_reaction_time_ms",
            "maximum_reaction_time_ms",
        )
        for field_name in statistic_fields:
            with self.subTest(field=field_name):
                with self.assertRaises(ValidationError):
                    AnalysisResult.objects.create(
                        **self.valid_result_values(**{field_name: -1})
                    )

    def test_zero_valid_attempts_rejects_statistics(self):
        with self.assertRaises(ValidationError):
            AnalysisResult.objects.create(
                participation=self.create_participation(),
                total_attempts=3,
                valid_attempts=0,
                correct_attempts=0,
                incorrect_attempts=0,
                mean_reaction_time_ms=200,
            )

    def test_valid_attempts_require_core_statistics(self):
        required_fields = (
            "mean_reaction_time_ms",
            "median_reaction_time_ms",
            "minimum_reaction_time_ms",
            "maximum_reaction_time_ms",
        )
        for field_name in required_fields:
            with self.subTest(field=field_name):
                with self.assertRaises(ValidationError):
                    AnalysisResult.objects.create(
                        **self.valid_result_values(**{field_name: None})
                    )

    def test_database_constraints_cannot_be_bypassed_with_update(self):
        result = AnalysisResult.objects.create(**self.valid_result_values())

        invalid_updates = (
            {"valid_attempts": 6},
            {"correct_attempts": 1},
            {"mean_reaction_time_ms": -1},
            {"median_reaction_time_ms": -1},
            {"standard_deviation_ms": -1},
            {"minimum_reaction_time_ms": -1},
            {"maximum_reaction_time_ms": -1},
            {
                "minimum_reaction_time_ms": 300,
                "maximum_reaction_time_ms": 200,
            },
        )
        for update_values in invalid_updates:
            with self.subTest(update=update_values):
                with self.assertRaises(IntegrityError), transaction.atomic():
                    AnalysisResult.objects.filter(pk=result.pk).update(**update_values)

    def test_model_is_registered_in_admin(self):
        self.assertIn(AnalysisResult, site._registry)
