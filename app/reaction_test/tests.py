"""Unit tests for the reaction-test persistence model."""

from datetime import timedelta

from django.contrib.admin.sites import site
from django.contrib.auth import get_user_model
from django.core.exceptions import ValidationError
from django.db import IntegrityError, transaction
from django.test import TestCase
from django.utils import timezone
from .models import AttemptPhase, ReactionAttempt
from experiments.models import Experiment
from participations.models import Participation

from .models import ReactionAttempt


class ReactionAttemptModelTests(TestCase):
    @classmethod
    def setUpTestData(cls):
        researcher = get_user_model().objects.create_user(
            email="reaction-test@example.com",
            password="a-secure-test-password",
            first_name="Dorothy",
            last_name="Vaughan",
        )
        experiment = Experiment.objects.create(
            researcher=researcher,
            name="Reaction attempt test",
            description="Experiment used to test reaction attempts.",
            practice_attempts=2,
            official_attempts=5,
            min_wait_time_ms=1000,
            max_wait_time_ms=3000,
        )
        cls.participation = Participation.objects.create(experiment=experiment)

    def valid_attempt_values(self, **overrides):
        started_at = timezone.now()
        values = {
            "participation": self.participation,
            "stimulus_number": 1,
            "expected_response": "SPACE",
            "participant_response": "SPACE",
            "reaction_time_ms": 250,
            "correct": True,
            "started_at": started_at,
            "responded_at": started_at + timedelta(milliseconds=250),
        }
        values.update(overrides)
        return values

    def test_valid_attempt_creation_and_relationship(self):
        attempt = ReactionAttempt.objects.create(**self.valid_attempt_values())

        self.assertEqual(attempt.participation, self.participation)
        self.assertEqual(self.participation.reaction_attempts.get(), attempt)
        self.assertEqual(
            str(attempt),
            f"Participation #{self.participation.pk} - Stimulus #1",
        )

    def test_reaction_time_must_be_positive(self):
        for invalid_time in (0, -1):
            with self.subTest(reaction_time_ms=invalid_time):
                with self.assertRaises(ValidationError):
                    ReactionAttempt.objects.create(
                        **self.valid_attempt_values(reaction_time_ms=invalid_time)
                    )

    def test_responded_at_cannot_precede_started_at(self):
        started_at = timezone.now()
        with self.assertRaises(ValidationError):
            ReactionAttempt.objects.create(
                **self.valid_attempt_values(
                    started_at=started_at,
                    responded_at=started_at - timedelta(milliseconds=1),
                )
            )

    def test_stimulus_number_must_be_positive(self):
        with self.assertRaises(ValidationError):
            ReactionAttempt.objects.create(
                **self.valid_attempt_values(stimulus_number=0)
            )

    def test_database_constraints_cannot_be_bypassed_with_update(self):
        attempt = ReactionAttempt.objects.create(**self.valid_attempt_values())

        with self.assertRaises(IntegrityError), transaction.atomic():
            ReactionAttempt.objects.filter(pk=attempt.pk).update(reaction_time_ms=0)

        with self.assertRaises(IntegrityError), transaction.atomic():
            ReactionAttempt.objects.filter(pk=attempt.pk).update(stimulus_number=0)

        with self.assertRaises(IntegrityError), transaction.atomic():
            ReactionAttempt.objects.filter(pk=attempt.pk).update(
                responded_at=attempt.started_at - timedelta(milliseconds=1)
            )

    def test_model_is_registered_in_admin(self):
        self.assertIn(ReactionAttempt, site._registry)
    def test_attempt_defaults_to_official_phase(self):
        attempt = ReactionAttempt.objects.create(**self.valid_attempt_values())

        self.assertEqual(attempt.phase, AttemptPhase.OFFICIAL)


    def test_attempt_defaults_to_valid(self):
        attempt = ReactionAttempt.objects.create(**self.valid_attempt_values())

        self.assertTrue(attempt.is_valid)


    def test_practice_attempt_can_be_created(self):
        attempt = ReactionAttempt.objects.create(
            **self.valid_attempt_values(
                phase=AttemptPhase.PRACTICE,
            )
        )

        self.assertEqual(attempt.phase, AttemptPhase.PRACTICE)


    def test_invalid_attempt_can_be_created(self):
        attempt = ReactionAttempt.objects.create(
            **self.valid_attempt_values(
                is_valid=False,
            )
        )

        self.assertFalse(attempt.is_valid)
    def test_phase_must_be_a_valid_choice(self):
        with self.assertRaises(ValidationError):
            ReactionAttempt.objects.create(
                **self.valid_attempt_values(
                    phase="INVALID",
                )
            )