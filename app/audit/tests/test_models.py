"""Tests for audit persistence models."""

from datetime import timedelta

from django.contrib.auth import get_user_model
from django.test import TestCase
from django.utils import timezone

from audit.models import AuditAction, AuditEvent
from experiments.models import Experiment
from participations.models import Participation


class AuditEventModelTests(TestCase):
    @classmethod
    def setUpTestData(cls):
        cls.actor = get_user_model().objects.create_user(
            email="audit-model@example.com",
            password="a-secure-test-password",
            first_name="Hedy",
            last_name="Lamarr",
        )
        cls.experiment = Experiment.objects.create(
            researcher=cls.actor,
            name="Audit model experiment",
            official_attempts=3,
            min_wait_time_ms=1000,
            max_wait_time_ms=3000,
        )
        cls.participation = Participation.objects.create(
            experiment=cls.experiment
        )

    def test_creates_event_with_relations(self):
        event = AuditEvent.objects.create(
            action=AuditAction.PARTICIPATION_STARTED,
            actor=self.actor,
            actor_identifier=self.actor.email,
            experiment=self.experiment,
            participation=self.participation,
            ip_address="127.0.0.1",
            metadata={"source": "test"},
        )

        self.assertIsNotNone(event.pk)
        self.assertEqual(event.actor, self.actor)
        self.assertEqual(event.experiment, self.experiment)
        self.assertEqual(event.participation, self.participation)

    def test_defaults_are_empty_and_relationships_are_optional(self):
        event = AuditEvent.objects.create(
            action=AuditAction.EXPORT_GENERATED
        )

        self.assertEqual(event.actor_identifier, "")
        self.assertEqual(event.metadata, {})
        self.assertIsNone(event.actor)
        self.assertIsNone(event.experiment)
        self.assertIsNone(event.participation)
        self.assertIsNone(event.ip_address)

    def test_default_ordering_is_descending(self):
        older = AuditEvent.objects.create(
            action=AuditAction.EXPERIMENT_CREATED
        )
        newer = AuditEvent.objects.create(
            action=AuditAction.EXPERIMENT_UPDATED
        )
        AuditEvent.objects.filter(pk=older.pk).update(
            created_at=timezone.now() - timedelta(days=1)
        )

        self.assertEqual(list(AuditEvent.objects.all()), [newer, older])

    def test_string_representation_contains_action_and_date(self):
        event = AuditEvent.objects.create(
            action=AuditAction.EXPERIMENT_STATUS_CHANGED
        )

        self.assertEqual(
            str(event),
            f"{event.action} at {event.created_at.isoformat()}",
        )
