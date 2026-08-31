"""Unit tests for reaction-attempt services."""

from datetime import timedelta

from django.contrib.auth import get_user_model
from django.core.exceptions import ValidationError
from django.test import TestCase
from django.utils import timezone
from core.choices import ParticipationStatus
from experiments.models import Experiment
from participations.models import Participation

from .models import AttemptPhase, ReactionAttempt
from .services import record_reaction_attempt


class RecordReactionAttemptTests(TestCase):
    """Tests for ``record_reaction_attempt``."""

    @classmethod
    def setUpTestData(cls):
        researcher = get_user_model().objects.create_user(
            email="reaction-service@example.com",
            password="a-secure-test-password",
            first_name="Katherine",
            last_name="Johnson",
        )
        cls.experiment = Experiment.objects.create(
            researcher=researcher,
            name="Reaction service test",
            description="Experiment used to test reaction-attempt recording.",
            practice_attempts=2,
            official_attempts=5,
            min_wait_time_ms=1000,
            max_wait_time_ms=3000,
            minimum_valid_reaction_time_ms=100,
            maximum_valid_reaction_time_ms=1500,
        )
        cls.participation = Participation.objects.create(
            experiment=cls.experiment
        )

    def record_attempt(self, *, duration_ms=500, **overrides):
        """Record an attempt with valid defaults and optional overrides."""

        started_at = overrides.pop("started_at", timezone.now())
        values = {
            "participation": self.participation,
            "stimulus_number": 1,
            "expected_response": "LEFT",
            "participant_response": "LEFT",
            "started_at": started_at,
            "responded_at": started_at + timedelta(milliseconds=duration_ms),
            "phase": AttemptPhase.OFFICIAL,
        }
        values.update(overrides)
        return record_reaction_attempt(**values)

    def test_creates_returns_and_associates_attempt(self):
        started_at = timezone.now()
        responded_at = started_at + timedelta(milliseconds=500)

        attempt = self.record_attempt(
            stimulus_number=3,
            expected_response="RIGHT",
            participant_response="LEFT",
            started_at=started_at,
            responded_at=responded_at,
            phase=AttemptPhase.PRACTICE,
        )

        self.assertIsInstance(attempt, ReactionAttempt)
        self.assertEqual(ReactionAttempt.objects.count(), 1)
        self.assertEqual(attempt.participation, self.participation)
        self.assertEqual(self.participation.reaction_attempts.get(), attempt)

        persisted_attempt = ReactionAttempt.objects.get(pk=attempt.pk)
        self.assertEqual(persisted_attempt.stimulus_number, 3)
        self.assertEqual(persisted_attempt.expected_response, "RIGHT")
        self.assertEqual(persisted_attempt.participant_response, "LEFT")
        self.assertEqual(persisted_attempt.started_at, started_at)
        self.assertEqual(persisted_attempt.responded_at, responded_at)
        self.assertEqual(persisted_attempt.phase, AttemptPhase.PRACTICE)

    def test_calculates_reaction_time_in_milliseconds(self):
        attempt = self.record_attempt(duration_ms=500)

        self.assertEqual(attempt.reaction_time_ms, 500)

    def test_calculates_correct_response_with_exact_comparison(self):
        correct_attempt = self.record_attempt(
            stimulus_number=1,
            expected_response="LEFT",
            participant_response="LEFT",
        )
        incorrect_attempt = self.record_attempt(
            stimulus_number=2,
            expected_response="LEFT",
            participant_response="left",
        )

        self.assertTrue(correct_attempt.correct)
        self.assertFalse(incorrect_attempt.correct)

    def test_validity_limits_are_inclusive(self):
        cases = (
            (100, True),
            (1500, True),
            (500, True),
            (99, False),
            (1501, False),
        )

        for stimulus_number, (duration_ms, expected_validity) in enumerate(
            cases,
            start=1,
        ):
            with self.subTest(duration_ms=duration_ms):
                attempt = self.record_attempt(
                    stimulus_number=stimulus_number,
                    duration_ms=duration_ms,
                )
                self.assertEqual(attempt.is_valid, expected_validity)

    def test_uses_current_experiment_validity_limits(self):
        self.experiment.minimum_valid_reaction_time_ms = 600
        self.experiment.maximum_valid_reaction_time_ms = 700
        self.experiment.save(
            update_fields=[
                "minimum_valid_reaction_time_ms",
                "maximum_valid_reaction_time_ms",
            ]
        )

        below_new_minimum = self.record_attempt(
            stimulus_number=1,
            duration_ms=500,
        )
        within_new_range = self.record_attempt(
            stimulus_number=2,
            duration_ms=650,
        )

        self.assertFalse(below_new_minimum.is_valid)
        self.assertTrue(within_new_range.is_valid)

    def test_persists_practice_and_official_phases(self):
        practice_attempt = self.record_attempt(
            stimulus_number=1,
            phase=AttemptPhase.PRACTICE,
        )
        official_attempt = self.record_attempt(
            stimulus_number=2,
            phase=AttemptPhase.OFFICIAL,
        )

        self.assertEqual(practice_attempt.phase, AttemptPhase.PRACTICE)
        self.assertEqual(official_attempt.phase, AttemptPhase.OFFICIAL)

    def test_responded_at_before_started_at_is_rejected_atomically(self):
        started_at = timezone.now()

        with self.assertRaises(ValidationError):
            self.record_attempt(
                started_at=started_at,
                responded_at=started_at - timedelta(milliseconds=1),
            )

        self.assertFalse(ReactionAttempt.objects.exists())

    def test_zero_duration_is_rejected_atomically(self):
        started_at = timezone.now()

        with self.assertRaises(ValidationError):
            self.record_attempt(
                started_at=started_at,
                responded_at=started_at,
            )

        self.assertFalse(ReactionAttempt.objects.exists())

    def test_invalid_phase_is_rejected_atomically(self):
        with self.assertRaises(ValidationError):
            self.record_attempt(phase="INVALID")

        self.assertFalse(ReactionAttempt.objects.exists())

    def test_rejects_completed_participation_without_creating_attempt(self):
        self.participation.status = ParticipationStatus.COMPLETED
        self.participation.end_time = timezone.now()
        self.participation.included = True
        self.participation.save()

        with self.assertRaisesMessage(
            ValidationError,
            "Reaction attempts can only be recorded for incomplete "
            "participations.",
        ):
            self.record_attempt()

        self.assertFalse(ReactionAttempt.objects.exists())

    def test_incomplete_participation_remains_supported(self):
        attempt = self.record_attempt()

        self.assertEqual(
            self.participation.status,
            ParticipationStatus.INCOMPLETE,
        )
        self.assertEqual(attempt.participation, self.participation)
