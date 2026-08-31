"""Tests for audit recording services."""

from django.contrib.auth import get_user_model
from django.contrib.auth.models import AnonymousUser
from django.core.exceptions import ValidationError
from django.test import RequestFactory, TestCase

from audit.models import AuditAction, AuditEvent
from audit.services import record_audit_event
from experiments.models import Experiment
from participations.models import Participation


class RecordAuditEventTests(TestCase):
    @classmethod
    def setUpTestData(cls):
        cls.actor = get_user_model().objects.create_user(
            email="audit-service@example.com",
            password="a-secure-test-password",
            first_name="Evelyn",
            last_name="Boyd Granville",
        )
        cls.experiment = Experiment.objects.create(
            researcher=cls.actor,
            name="Audit service experiment",
            official_attempts=3,
            min_wait_time_ms=1000,
            max_wait_time_ms=3000,
        )
        cls.other_experiment = Experiment.objects.create(
            researcher=cls.actor,
            name="Explicit audit experiment",
            official_attempts=3,
            min_wait_time_ms=1000,
            max_wait_time_ms=3000,
        )
        cls.participation = Participation.objects.create(
            experiment=cls.experiment
        )
        cls.request_factory = RequestFactory()

    def request(self, *, user=None, remote_addr="127.0.0.1"):
        request = self.request_factory.get(
            "/audit-test/",
            REMOTE_ADDR=remote_addr,
            HTTP_X_FORWARDED_FOR="203.0.113.25",
        )
        request.user = user if user is not None else AnonymousUser()
        return request

    def test_creates_and_returns_event_for_valid_action(self):
        event = record_audit_event(
            action=AuditAction.EXPERIMENT_CREATED,
            experiment=self.experiment,
        )

        self.assertIsInstance(event, AuditEvent)
        self.assertEqual(AuditEvent.objects.get(), event)

    def test_rejects_unknown_action(self):
        with self.assertRaises(ValidationError):
            record_audit_event(action="UNKNOWN_ACTION")

        self.assertFalse(AuditEvent.objects.exists())

    def test_uses_authenticated_request_user_and_copies_email(self):
        event = record_audit_event(
            action=AuditAction.EXPERIMENT_UPDATED,
            request=self.request(user=self.actor),
        )

        self.assertEqual(event.actor, self.actor)
        self.assertEqual(event.actor_identifier, self.actor.email)

    def test_does_not_use_anonymous_user_as_actor(self):
        event = record_audit_event(
            action=AuditAction.EXPORT_GENERATED,
            request=self.request(),
        )

        self.assertIsNone(event.actor)
        self.assertEqual(event.actor_identifier, "")

    def test_can_record_request_ip_without_inferencing_authenticated_actor(self):
        event = record_audit_event(
            action=AuditAction.PARTICIPATION_STARTED,
            request=self.request(
                user=self.actor,
                remote_addr="198.51.100.7",
            ),
            participation=self.participation,
            use_request_user=False,
        )

        self.assertIsNone(event.actor)
        self.assertEqual(event.actor_identifier, "")
        self.assertEqual(event.ip_address, "198.51.100.7")

    def test_accepts_explicit_actor_without_request(self):
        event = record_audit_event(
            action=AuditAction.EXPERIMENT_CREATED,
            actor=self.actor,
        )

        self.assertEqual(event.actor, self.actor)
        self.assertEqual(event.actor_identifier, self.actor.email)

    def test_derives_experiment_from_participation(self):
        event = record_audit_event(
            action=AuditAction.PARTICIPATION_STARTED,
            participation=self.participation,
        )

        self.assertEqual(event.experiment, self.experiment)
        self.assertEqual(event.participation, self.participation)

    def test_preserves_explicit_experiment(self):
        event = record_audit_event(
            action=AuditAction.PARTICIPATION_COMPLETED,
            experiment=self.other_experiment,
            participation=self.participation,
        )

        self.assertEqual(event.experiment, self.other_experiment)

    def test_uses_remote_addr_and_ignores_forwarded_for(self):
        event = record_audit_event(
            action=AuditAction.EXPORT_GENERATED,
            request=self.request(remote_addr="192.0.2.10"),
        )

        self.assertEqual(event.ip_address, "192.0.2.10")

    def test_uses_no_ip_without_request(self):
        event = record_audit_event(action=AuditAction.EXPORT_GENERATED)

        self.assertIsNone(event.ip_address)

    def test_uses_empty_metadata_when_none(self):
        event = record_audit_event(
            action=AuditAction.EXPERIMENT_CREATED,
            metadata=None,
        )

        self.assertEqual(event.metadata, {})

    def test_rejects_non_dictionary_metadata(self):
        with self.assertRaises(ValidationError):
            record_audit_event(
                action=AuditAction.EXPERIMENT_CREATED,
                metadata=["not", "a", "dictionary"],
            )

        self.assertFalse(AuditEvent.objects.exists())

    def test_persists_metadata_dictionary(self):
        metadata = {"status": "ACTIVE"}

        event = record_audit_event(
            action=AuditAction.EXPERIMENT_STATUS_CHANGED,
            metadata=metadata,
        )

        self.assertEqual(event.metadata, metadata)
