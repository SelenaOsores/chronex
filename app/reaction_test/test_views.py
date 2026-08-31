"""Tests for the public reaction-test practice and official views."""

import json
import uuid
from datetime import timedelta
from decimal import Decimal
from unittest.mock import patch

from django.contrib.auth import get_user_model
from django.test import TestCase
from django.urls import reverse
from django.utils import timezone

from audit.models import AuditAction, AuditEvent
from core.choices import ExperimentStatus, ParticipationStatus, VariableType
from experiments.models import Experiment, Variable
from participations.models import Participation, VariableResponse
from analysis.models import AnalysisResult

from .models import AttemptPhase, ReactionAttempt
from .services import record_reaction_attempt as persist_reaction_attempt
from .views import (
    BROWSER_TOKEN_SESSION_KEY,
    _official_state_key,
    _practice_state_key,
)


class PracticeFlowViewTests(TestCase):
    @classmethod
    def setUpTestData(cls):
        researcher = get_user_model().objects.create_user(
            email="practice-flow@example.com",
            password="a-secure-test-password",
            first_name="Adele",
            last_name="Goldberg",
        )
        cls.experiment = Experiment.objects.create(
            researcher=researcher,
            name="Practice flow experiment",
            description="Experiment used to test the public practice flow.",
            status=ExperimentStatus.ACTIVE,
            practice_attempts=2,
            official_attempts=5,
            min_wait_time_ms=1000,
            max_wait_time_ms=3000,
            minimum_valid_reaction_time_ms=100,
            maximum_valid_reaction_time_ms=1500,
        )
        cls.variable = Variable.objects.create(
            experiment=cls.experiment,
            name="Sleep hours",
            type=VariableType.NUMERIC,
            order=1,
        )
        cls.browser_token = uuid.uuid4()
        cls.participation = Participation.objects.create(
            experiment=cls.experiment,
            browser_token=cls.browser_token,
        )
        VariableResponse.objects.create(
            participation=cls.participation,
            variable=cls.variable,
            numeric_value=Decimal("7.50"),
        )

    def set_browser_session(self, browser_token=None):
        session = self.client.session
        session[BROWSER_TOKEN_SESSION_KEY] = str(
            browser_token or self.browser_token
        )
        session.save()

    def set_active_stimulus(
        self,
        *,
        stimulus_number=1,
        expected_response="LEFT",
    ):
        session = self.client.session
        session[_practice_state_key(self.participation.pk)] = {
            "stimulus_number": stimulus_number,
            "expected_response": expected_response,
        }
        session.save()

    def url(self, name):
        return reverse(
            f"reaction_test:{name}",
            kwargs={"pk": self.participation.pk},
        )

    def post_response(self, payload=None, *, raw_body=None):
        if raw_body is not None:
            body = raw_body
        else:
            body = json.dumps(
                payload
                or {
                    "participant_response": "LEFT",
                    "reaction_time_ms": 425,
                }
            )
        return self.client.post(
            self.url("practice_respond"),
            data=body,
            content_type="application/json",
        )

    def create_practice_attempt(
        self,
        stimulus_number,
        *,
        expected_response="LEFT",
        participant_response="LEFT",
        reaction_time_ms=425,
    ):
        started_at = timezone.now()
        return ReactionAttempt.objects.create(
            participation=self.participation,
            stimulus_number=stimulus_number,
            expected_response=expected_response,
            participant_response=participant_response,
            reaction_time_ms=reaction_time_ms,
            correct=expected_response == participant_response,
            started_at=started_at,
            responded_at=started_at
            + timedelta(milliseconds=reaction_time_ms),
            phase=AttemptPhase.PRACTICE,
            is_valid=True,
        )

    def complete_participation(self):
        self.participation.status = ParticipationStatus.COMPLETED
        self.participation.end_time = timezone.now()
        self.participation.included = True
        self.participation.save()

    def test_owner_can_access_practice_and_see_total_attempts(self):
        self.set_browser_session()

        response = self.client.get(self.url("practice"))

        self.assertEqual(response.status_code, 200)
        self.assertContains(response, "Práctica")
        self.assertContains(response, "0 de 2")

    def test_other_browser_cannot_access_practice(self):
        self.set_browser_session(uuid.uuid4())

        self.assertEqual(self.client.get(self.url("practice")).status_code, 404)

    def test_missing_session_cannot_access_practice(self):
        self.assertEqual(self.client.get(self.url("practice")).status_code, 404)

    def test_completed_participation_cannot_access_practice(self):
        self.set_browser_session()
        self.complete_participation()

        self.assertEqual(self.client.get(self.url("practice")).status_code, 404)

    def test_incomplete_variables_redirect_to_variables_form(self):
        self.set_browser_session()
        self.participation.variable_responses.all().delete()

        response = self.client.get(self.url("practice"))

        self.assertRedirects(
            response,
            reverse(
                "participations:variables",
                kwargs={"pk": self.participation.pk},
            ),
        )

    def test_practice_redirects_to_complete_after_all_attempts(self):
        self.set_browser_session()
        self.create_practice_attempt(1)
        self.create_practice_attempt(2)

        response = self.client.get(self.url("practice"))

        self.assertRedirects(response, self.url("practice_complete"))

    def test_entering_practice_removes_old_active_stimulus(self):
        self.set_browser_session()
        self.set_active_stimulus()

        self.client.get(self.url("practice"))

        self.assertNotIn(
            _practice_state_key(self.participation.pk),
            self.client.session,
        )

    def test_practice_next_requires_post(self):
        self.set_browser_session()

        self.assertEqual(
            self.client.get(self.url("practice_next")).status_code,
            405,
        )

    @patch("reaction_test.views.randbelow", return_value=2000)
    @patch("reaction_test.views.choice", return_value="RIGHT")
    def test_practice_next_creates_active_stimulus(self, choice_mock, wait_mock):
        self.set_browser_session()

        response = self.client.post(self.url("practice_next"))

        self.assertEqual(response.status_code, 200)
        data = response.json()
        self.assertFalse(data["complete"])
        self.assertEqual(data["stimulus_number"], 1)
        self.assertEqual(data["expected_response"], "RIGHT")
        self.assertEqual(data["wait_time_ms"], 3000)
        self.assertIn(data["expected_response"], {"LEFT", "RIGHT"})
        self.assertGreaterEqual(data["wait_time_ms"], 1000)
        self.assertLessEqual(data["wait_time_ms"], 3000)
        self.assertEqual(
            self.client.session[_practice_state_key(self.participation.pk)],
            {"stimulus_number": 1, "expected_response": "RIGHT"},
        )
        choice_mock.assert_called_once()
        wait_mock.assert_called_once_with(2001)
        self.assertFalse(ReactionAttempt.objects.exists())

    def test_practice_next_uses_next_stimulus_number(self):
        self.set_browser_session()
        self.create_practice_attempt(1)

        response = self.client.post(self.url("practice_next"))

        self.assertEqual(response.json()["stimulus_number"], 2)

    @patch("reaction_test.views.choice", return_value="LEFT")
    def test_practice_next_reuses_existing_active_stimulus(self, choice_mock):
        self.set_browser_session()
        first = self.client.post(self.url("practice_next")).json()

        second = self.client.post(self.url("practice_next")).json()

        self.assertEqual(first["stimulus_number"], second["stimulus_number"])
        self.assertEqual(first["expected_response"], second["expected_response"])
        choice_mock.assert_called_once()
        self.assertFalse(ReactionAttempt.objects.exists())

    def test_practice_next_reports_complete_at_limit(self):
        self.set_browser_session()
        self.create_practice_attempt(1)
        self.create_practice_attempt(2)

        response = self.client.post(self.url("practice_next"))

        self.assertTrue(response.json()["complete"])
        self.assertEqual(
            response.json()["redirect_url"],
            self.url("practice_complete"),
        )

    @patch(
        "reaction_test.views.record_reaction_attempt",
        side_effect=persist_reaction_attempt,
    )
    def test_response_uses_service_and_persists_practice_attempt(self, service_mock):
        self.set_browser_session()
        self.set_active_stimulus(expected_response="LEFT")

        response = self.post_response()

        self.assertEqual(response.status_code, 200)
        attempt = ReactionAttempt.objects.get()
        self.assertEqual(attempt.phase, AttemptPhase.PRACTICE)
        self.assertEqual(attempt.participant_response, "LEFT")
        self.assertTrue(attempt.correct)
        self.assertEqual(attempt.reaction_time_ms, 425)
        self.assertTrue(response.json()["is_valid"])
        self.assertNotIn(
            _practice_state_key(self.participation.pk),
            self.client.session,
        )
        service_mock.assert_called_once()
        self.assertEqual(
            service_mock.call_args.kwargs["phase"],
            AttemptPhase.PRACTICE,
        )

    def test_response_can_be_incorrect(self):
        self.set_browser_session()
        self.set_active_stimulus(expected_response="RIGHT")

        response = self.post_response(
            {"participant_response": "LEFT", "reaction_time_ms": 425}
        )

        self.assertFalse(response.json()["correct"])
        self.assertFalse(ReactionAttempt.objects.get().correct)

    def test_response_outside_scientific_range_is_saved_as_invalid(self):
        self.set_browser_session()
        self.set_active_stimulus()

        response = self.post_response(
            {"participant_response": "LEFT", "reaction_time_ms": 50}
        )

        self.assertEqual(response.status_code, 200)
        self.assertFalse(response.json()["is_valid"])
        self.assertFalse(ReactionAttempt.objects.get().is_valid)

    def test_response_without_active_stimulus_returns_409(self):
        self.set_browser_session()

        response = self.post_response()

        self.assertEqual(response.status_code, 409)
        self.assertFalse(ReactionAttempt.objects.exists())

    def test_active_stimulus_cannot_be_reused(self):
        self.set_browser_session()
        self.set_active_stimulus()
        self.assertEqual(self.post_response().status_code, 200)

        response = self.post_response()

        self.assertEqual(response.status_code, 409)
        self.assertEqual(ReactionAttempt.objects.count(), 1)

    def test_duplicate_stimulus_number_returns_409(self):
        self.set_browser_session()
        self.create_practice_attempt(1)
        self.set_active_stimulus(stimulus_number=1)

        response = self.post_response()

        self.assertEqual(response.status_code, 409)
        self.assertEqual(ReactionAttempt.objects.count(), 1)

    def test_invalid_participant_response_returns_400(self):
        self.set_browser_session()
        self.set_active_stimulus()

        response = self.post_response(
            {"participant_response": "UP", "reaction_time_ms": 425}
        )

        self.assertEqual(response.status_code, 400)
        self.assertFalse(ReactionAttempt.objects.exists())

    def test_invalid_reaction_times_return_400(self):
        self.set_browser_session()
        self.set_active_stimulus()

        for reaction_time_ms in (0, -1, True, 60_001):
            with self.subTest(reaction_time_ms=reaction_time_ms):
                response = self.post_response(
                    {
                        "participant_response": "LEFT",
                        "reaction_time_ms": reaction_time_ms,
                    }
                )
                self.assertEqual(response.status_code, 400)

        self.assertFalse(ReactionAttempt.objects.exists())

    def test_invalid_json_returns_400(self):
        self.set_browser_session()
        self.set_active_stimulus()

        response = self.post_response(raw_body="{invalid-json")

        self.assertEqual(response.status_code, 400)
        self.assertFalse(ReactionAttempt.objects.exists())

    def test_response_cannot_exceed_practice_attempt_limit(self):
        self.set_browser_session()
        self.create_practice_attempt(1)
        self.create_practice_attempt(2)
        self.set_active_stimulus(stimulus_number=3)

        response = self.post_response()

        self.assertEqual(response.status_code, 409)
        self.assertEqual(ReactionAttempt.objects.count(), 2)

    def test_other_browser_cannot_respond(self):
        self.set_browser_session(uuid.uuid4())
        self.set_active_stimulus()

        self.assertEqual(self.post_response().status_code, 404)
        self.assertFalse(ReactionAttempt.objects.exists())

    def test_completed_participation_cannot_respond(self):
        self.set_browser_session()
        self.set_active_stimulus()
        self.complete_participation()

        self.assertEqual(self.post_response().status_code, 404)
        self.assertFalse(ReactionAttempt.objects.exists())

    def test_last_response_reports_completion_and_redirect(self):
        self.set_browser_session()
        self.create_practice_attempt(1)
        self.set_active_stimulus(stimulus_number=2)

        response = self.post_response()

        data = response.json()
        self.assertTrue(data["complete"])
        self.assertEqual(data["completed_attempts"], 2)
        self.assertEqual(data["total_attempts"], 2)
        self.assertEqual(data["redirect_url"], self.url("practice_complete"))

    def test_practice_complete_requires_all_attempts(self):
        self.set_browser_session()

        response = self.client.get(self.url("practice_complete"))

        self.assertRedirects(response, self.url("practice"))

    def test_practice_complete_renders_after_all_attempts(self):
        self.set_browser_session()
        self.create_practice_attempt(1)
        self.create_practice_attempt(2)

        response = self.client.get(self.url("practice_complete"))

        self.assertEqual(response.status_code, 200)
        self.assertContains(response, "Práctica completada")

    def test_practice_complete_supports_zero_practice_attempts(self):
        self.set_browser_session()
        self.experiment.practice_attempts = 0
        self.experiment.save(update_fields=["practice_attempts"])

        response = self.client.get(self.url("practice_complete"))

        self.assertEqual(response.status_code, 200)
        self.assertContains(response, "Práctica completada")


class OfficialFlowViewTests(TestCase):
    @classmethod
    def setUpTestData(cls):
        researcher = get_user_model().objects.create_user(
            email="official-flow@example.com",
            password="a-secure-test-password",
            first_name="Margaret",
            last_name="Hamilton",
        )
        cls.experiment = Experiment.objects.create(
            researcher=researcher,
            name="Official flow experiment",
            description="Experiment used to test the official reaction phase.",
            status=ExperimentStatus.ACTIVE,
            practice_attempts=2,
            official_attempts=2,
            min_wait_time_ms=1000,
            max_wait_time_ms=3000,
            minimum_valid_reaction_time_ms=100,
            maximum_valid_reaction_time_ms=1500,
        )
        cls.variable = Variable.objects.create(
            experiment=cls.experiment,
            name="Sleep hours",
            type=VariableType.NUMERIC,
            order=1,
        )
        cls.browser_token = uuid.uuid4()
        cls.participation = Participation.objects.create(
            experiment=cls.experiment,
            browser_token=cls.browser_token,
        )
        VariableResponse.objects.create(
            participation=cls.participation,
            variable=cls.variable,
            numeric_value=Decimal("8.00"),
        )
        for stimulus_number in (1, 2):
            started_at = timezone.now()
            ReactionAttempt.objects.create(
                participation=cls.participation,
                stimulus_number=stimulus_number,
                expected_response="LEFT",
                participant_response="LEFT",
                reaction_time_ms=300,
                correct=True,
                started_at=started_at,
                responded_at=started_at + timedelta(milliseconds=300),
                phase=AttemptPhase.PRACTICE,
                is_valid=True,
            )

    def set_browser_session(self, browser_token=None):
        session = self.client.session
        session[BROWSER_TOKEN_SESSION_KEY] = str(
            browser_token or self.browser_token
        )
        session.save()

    def set_active_stimulus(
        self,
        *,
        stimulus_number=1,
        expected_response="LEFT",
    ):
        session = self.client.session
        session[_official_state_key(self.participation.pk)] = {
            "stimulus_number": stimulus_number,
            "expected_response": expected_response,
        }
        session.save()

    def url(self, name):
        return reverse(
            f"reaction_test:{name}",
            kwargs={"pk": self.participation.pk},
        )

    def analysis_url(self):
        return reverse(
            "analysis:result",
            kwargs={"pk": self.participation.pk},
        )

    def post_response(self, payload=None, *, raw_body=None):
        body = raw_body
        if body is None:
            body = json.dumps(
                payload
                or {
                    "participant_response": "LEFT",
                    "reaction_time_ms": 425,
                }
            )
        return self.client.post(
            self.url("official_respond"),
            data=body,
            content_type="application/json",
        )

    def create_official_attempt(
        self,
        stimulus_number,
        *,
        participant_response="LEFT",
        reaction_time_ms=425,
    ):
        started_at = timezone.now()
        return ReactionAttempt.objects.create(
            participation=self.participation,
            stimulus_number=stimulus_number,
            expected_response="LEFT",
            participant_response=participant_response,
            reaction_time_ms=reaction_time_ms,
            correct=participant_response == "LEFT",
            started_at=started_at,
            responded_at=started_at
            + timedelta(milliseconds=reaction_time_ms),
            phase=AttemptPhase.OFFICIAL,
            is_valid=True,
        )

    def test_owner_can_access_official_after_practice(self):
        self.set_browser_session()

        response = self.client.get(self.url("official"))

        self.assertEqual(response.status_code, 200)
        self.assertContains(response, "Fase oficial")
        self.assertContains(response, "0 de 2")

    def test_official_redirects_to_practice_when_practice_is_incomplete(self):
        self.set_browser_session()
        ReactionAttempt.objects.filter(phase=AttemptPhase.PRACTICE).delete()

        response = self.client.get(self.url("official"))

        self.assertRedirects(response, self.url("practice"))

    def test_other_browser_cannot_access_official(self):
        self.set_browser_session(uuid.uuid4())

        self.assertEqual(self.client.get(self.url("official")).status_code, 404)

    def test_completed_participation_cannot_access_official(self):
        self.set_browser_session()
        self.participation.status = ParticipationStatus.COMPLETED
        self.participation.end_time = timezone.now()
        self.participation.included = True
        self.participation.save()

        self.assertEqual(self.client.get(self.url("official")).status_code, 404)

    def test_official_redirects_to_complete_at_attempt_limit(self):
        self.set_browser_session()
        self.create_official_attempt(1)
        self.create_official_attempt(2)

        response = self.client.get(self.url("official"))

        self.assertEqual(response.status_code, 302)
        self.assertEqual(response.url, self.url("official_complete"))

    @patch("reaction_test.views.choice", return_value="RIGHT")
    @patch("reaction_test.views.randbelow", return_value=0)
    def test_official_next_issues_server_stimulus(self, wait_mock, choice_mock):
        self.set_browser_session()

        response = self.client.post(self.url("official_next"))

        data = response.json()
        self.assertEqual(data["stimulus_number"], 1)
        self.assertEqual(data["expected_response"], "RIGHT")
        self.assertEqual(data["wait_time_ms"], 1000)
        self.assertFalse(data["complete"])
        self.assertFalse(
            ReactionAttempt.objects.filter(phase=AttemptPhase.OFFICIAL).exists()
        )
        choice_mock.assert_called_once()
        wait_mock.assert_called_once_with(2001)

    @patch(
        "reaction_test.views.record_reaction_attempt",
        side_effect=persist_reaction_attempt,
    )
    def test_official_response_uses_service_and_persists(self, service_mock):
        self.set_browser_session()
        self.set_active_stimulus()

        response = self.post_response()

        self.assertEqual(response.status_code, 200)
        attempt = ReactionAttempt.objects.get(phase=AttemptPhase.OFFICIAL)
        self.assertEqual(attempt.stimulus_number, 1)
        self.assertEqual(attempt.reaction_time_ms, 425)
        self.assertTrue(attempt.correct)
        self.assertEqual(
            service_mock.call_args.kwargs["phase"],
            AttemptPhase.OFFICIAL,
        )

    def test_official_response_can_be_incorrect(self):
        self.set_browser_session()
        self.set_active_stimulus(expected_response="RIGHT")

        response = self.post_response(
            {"participant_response": "LEFT", "reaction_time_ms": 425}
        )

        self.assertFalse(response.json()["correct"])
        self.assertFalse(
            ReactionAttempt.objects.get(phase=AttemptPhase.OFFICIAL).correct
        )

    def test_official_state_is_removed_after_response(self):
        self.set_browser_session()
        self.set_active_stimulus()

        self.post_response()

        self.assertNotIn(
            _official_state_key(self.participation.pk),
            self.client.session,
        )

    def test_official_stimulus_cannot_be_answered_twice(self):
        self.set_browser_session()
        self.set_active_stimulus()
        self.assertEqual(self.post_response().status_code, 200)

        self.set_active_stimulus()
        response = self.post_response()

        self.assertEqual(response.status_code, 409)
        self.assertEqual(
            ReactionAttempt.objects.filter(phase=AttemptPhase.OFFICIAL).count(),
            1,
        )

    def test_official_response_rejects_invalid_times(self):
        self.set_browser_session()
        self.set_active_stimulus()

        for reaction_time_ms in (0, -1, True, 60_001):
            with self.subTest(reaction_time_ms=reaction_time_ms):
                response = self.post_response(
                    {
                        "participant_response": "LEFT",
                        "reaction_time_ms": reaction_time_ms,
                    }
                )
                self.assertEqual(response.status_code, 400)

        self.assertFalse(
            ReactionAttempt.objects.filter(phase=AttemptPhase.OFFICIAL).exists()
        )
        self.assertFalse(
            AuditEvent.objects.filter(
                action=AuditAction.PARTICIPATION_COMPLETED
            ).exists()
        )

    def test_official_response_rejects_invalid_json(self):
        self.set_browser_session()
        self.set_active_stimulus()

        response = self.post_response(raw_body="{invalid-json")

        self.assertEqual(response.status_code, 400)
        self.assertFalse(
            ReactionAttempt.objects.filter(phase=AttemptPhase.OFFICIAL).exists()
        )

    def test_official_response_cannot_exceed_maximum(self):
        self.set_browser_session()
        self.create_official_attempt(1)
        self.create_official_attempt(2)
        self.set_active_stimulus(stimulus_number=3)

        response = self.post_response()

        self.assertEqual(response.status_code, 409)
        self.assertEqual(
            ReactionAttempt.objects.filter(phase=AttemptPhase.OFFICIAL).count(),
            2,
        )

    def test_last_official_response_finishes_and_creates_analysis(self):
        self.set_browser_session()
        self.create_official_attempt(1)
        self.set_active_stimulus(stimulus_number=2)

        response = self.post_response()

        data = response.json()
        self.assertTrue(data["complete"])
        self.assertEqual(data["redirect_url"], self.analysis_url())
        self.participation.refresh_from_db()
        self.assertEqual(
            self.participation.status,
            ParticipationStatus.COMPLETED,
        )
        result = AnalysisResult.objects.get(
            participation=self.participation
        )
        self.assertEqual(result.total_attempts, 2)
        self.assertEqual(result.valid_attempts, 2)
        self.assertNotIn(
            _official_state_key(self.participation.pk),
            self.client.session,
        )
        event = AuditEvent.objects.get(
            action=AuditAction.PARTICIPATION_COMPLETED
        )
        self.assertEqual(event.experiment, self.experiment)
        self.assertEqual(event.participation, self.participation)
        self.assertIsNone(event.actor)
        self.assertEqual(event.ip_address, "127.0.0.1")

    def test_official_complete_recovers_pending_finalization(self):
        self.set_browser_session()
        self.create_official_attempt(1)
        self.create_official_attempt(2)

        response = self.client.get(self.url("official_complete"))

        self.assertRedirects(response, self.analysis_url())
        self.participation.refresh_from_db()
        self.assertEqual(
            self.participation.status,
            ParticipationStatus.COMPLETED,
        )
        self.assertTrue(
            AnalysisResult.objects.filter(
                participation=self.participation
            ).exists()
        )
        self.assertEqual(
            AuditEvent.objects.filter(
                action=AuditAction.PARTICIPATION_COMPLETED,
                participation=self.participation,
            ).count(),
            1,
        )

    def test_refresh_after_completion_does_not_duplicate_audit(self):
        self.set_browser_session()
        self.create_official_attempt(1)
        self.set_active_stimulus(stimulus_number=2)
        self.post_response()

        response = self.client.get(self.url("official_complete"))

        self.assertRedirects(response, self.analysis_url())
        self.assertEqual(
            AuditEvent.objects.filter(
                action=AuditAction.PARTICIPATION_COMPLETED,
                participation=self.participation,
            ).count(),
            1,
        )

    @patch(
        "participations.services.calculate_analysis_result",
        side_effect=RuntimeError("Analysis failed"),
    )
    def test_failed_finalization_does_not_persist_attempt_or_audit(
        self,
        calculate_mock,
    ):
        self.set_browser_session()
        self.create_official_attempt(1)
        self.set_active_stimulus(stimulus_number=2)

        with self.assertRaises(RuntimeError):
            self.post_response()

        calculate_mock.assert_called_once()
        self.participation.refresh_from_db()
        self.assertEqual(
            self.participation.status,
            ParticipationStatus.INCOMPLETE,
        )
        self.assertEqual(
            ReactionAttempt.objects.filter(
                participation=self.participation,
                phase=AttemptPhase.OFFICIAL,
            ).count(),
            1,
        )
        self.assertFalse(
            AuditEvent.objects.filter(
                action=AuditAction.PARTICIPATION_COMPLETED
            ).exists()
        )
