"""Tests for authenticated CSV download views."""

import csv
import io
from datetime import timedelta

from django.contrib.auth import get_user_model
from django.test import TestCase
from django.urls import reverse
from django.utils import timezone

from audit.models import AuditAction, AuditEvent
from core.choices import ParticipationStatus
from experiments.models import Experiment
from participations.models import Participation
from reaction_test.models import AttemptPhase, ReactionAttempt

from exports.services import (
    official_attempts_export_filename,
    participations_export_filename,
)


class ExportViewTests(TestCase):
    """Verify authentication, ownership, downloads, and audit events."""

    @classmethod
    def setUpTestData(cls):
        user_model = get_user_model()
        cls.owner = user_model.objects.create_user(
            email="export-owner@example.com",
            password="a-secure-test-password",
            first_name="Export",
            last_name="Owner",
        )
        cls.other_user = user_model.objects.create_user(
            email="other-exporter@example.com",
            password="a-secure-test-password",
            first_name="Other",
            last_name="Researcher",
        )
        cls.experiment = cls.create_experiment(cls.owner, "Owned experiment")
        cls.other_experiment = cls.create_experiment(
            cls.other_user,
            "Private other experiment",
        )

        now = timezone.now()
        cls.participation = Participation.objects.create(
            experiment=cls.experiment,
            start_time=now - timedelta(minutes=2),
            end_time=now,
            status=ParticipationStatus.COMPLETED,
            included=True,
        )
        cls.other_participation = Participation.objects.create(
            experiment=cls.other_experiment,
        )
        cls.attempt = ReactionAttempt.objects.create(
            participation=cls.participation,
            stimulus_number=1,
            expected_response="LEFT",
            participant_response="LEFT",
            reaction_time_ms=250,
            correct=True,
            started_at=now,
            responded_at=now + timedelta(milliseconds=250),
            phase=AttemptPhase.OFFICIAL,
            is_valid=True,
        )
        ReactionAttempt.objects.create(
            participation=cls.other_participation,
            stimulus_number=99,
            expected_response="RIGHT",
            participant_response="RIGHT",
            reaction_time_ms=999,
            correct=True,
            started_at=now,
            responded_at=now + timedelta(milliseconds=999),
            phase=AttemptPhase.OFFICIAL,
            is_valid=True,
        )

    @classmethod
    def create_experiment(cls, researcher, name):
        return Experiment.objects.create(
            researcher=researcher,
            name=name,
            description="Experiment used by export view tests.",
            practice_attempts=1,
            official_attempts=3,
            min_wait_time_ms=1000,
            max_wait_time_ms=3000,
        )

    def assert_csv_response(self, response, filename):
        self.assertEqual(response.status_code, 200)
        self.assertTrue(response["Content-Type"].startswith("text/csv"))
        self.assertEqual(
            response["Content-Disposition"],
            f'attachment; filename="{filename}"',
        )
        self.assertTrue(response.content.startswith(b"\xef\xbb\xbf"))

    def assert_export_event(self, export_type):
        event = AuditEvent.objects.get()
        self.assertEqual(event.action, AuditAction.EXPORT_GENERATED)
        self.assertEqual(event.actor, self.owner)
        self.assertEqual(event.actor_identifier, self.owner.email)
        self.assertEqual(event.experiment, self.experiment)
        self.assertEqual(
            event.metadata,
            {
                "export_type": export_type,
                "format": "csv",
            },
        )

    def test_anonymous_user_is_redirected_without_audit_event(self):
        urls = (
            reverse("exports:participations", args=[self.experiment.pk]),
            reverse("exports:official_attempts", args=[self.experiment.pk]),
        )

        for url in urls:
            with self.subTest(url=url):
                AuditEvent.objects.all().delete()
                response = self.client.get(url)
                self.assertEqual(response.status_code, 302)
                self.assertEqual(AuditEvent.objects.count(), 0)

    def test_owner_downloads_participations_and_creates_audit_event(self):
        self.client.force_login(self.owner)
        response = self.client.get(
            reverse("exports:participations", args=[self.experiment.pk])
        )

        self.assert_csv_response(
            response,
            participations_export_filename(self.experiment),
        )
        self.assert_export_event("participations")

    def test_owner_downloads_official_attempts_and_creates_audit_event(self):
        self.client.force_login(self.owner)
        response = self.client.get(
            reverse("exports:official_attempts", args=[self.experiment.pk])
        )

        self.assert_csv_response(
            response,
            official_attempts_export_filename(self.experiment),
        )
        self.assert_export_event("official_attempts")

    def test_other_user_receives_404_without_audit_event(self):
        self.client.force_login(self.other_user)
        urls = (
            reverse("exports:participations", args=[self.experiment.pk]),
            reverse("exports:official_attempts", args=[self.experiment.pk]),
        )

        for url in urls:
            with self.subTest(url=url):
                response = self.client.get(url)
                self.assertEqual(response.status_code, 404)
        self.assertEqual(AuditEvent.objects.count(), 0)

    def test_participations_download_does_not_leak_other_experiment_data(self):
        self.client.force_login(self.owner)
        response = self.client.get(
            reverse("exports:participations", args=[self.experiment.pk])
        )
        rows = list(
            csv.DictReader(
                io.StringIO(response.content.decode("utf-8-sig")),
                delimiter=";",
            )
        )

        self.assertEqual(len(rows), 1)
        self.assertNotEqual(
            rows[0]["Participaci\u00f3n"],
            str(self.other_participation.pk),
        )

    def test_attempt_download_does_not_leak_other_experiment_data(self):
        self.client.force_login(self.owner)
        response = self.client.get(
            reverse("exports:official_attempts", args=[self.experiment.pk])
        )
        rows = list(
            csv.DictReader(
                io.StringIO(response.content.decode("utf-8-sig")),
                delimiter=";",
            )
        )

        self.assertEqual(len(rows), 1)
        self.assertEqual(rows[0]["Intento"], str(self.attempt.pk))
