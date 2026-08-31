"""Tests for participation lifecycle services."""

import uuid
from datetime import timedelta
from decimal import Decimal
from unittest.mock import patch

from django.contrib.auth import get_user_model
from django.contrib.auth.models import AnonymousUser
from django.core.exceptions import PermissionDenied, ValidationError
from django.test import RequestFactory, TestCase
from django.utils import timezone

from analysis.models import AnalysisResult
from audit.models import AuditAction, AuditEvent
from core.choices import ExperimentStatus, ParticipationStatus, VariableType
from experiments.models import Experiment, Variable, VariableOption

from .models import Participation, VariableResponse
from .services import (
    ExperimentUnavailableError,
    MANUAL_EXCLUSION_REASON,
    exclude_participation_from_analysis,
    finish_participation,
    get_experiment_unavailability_reason,
    include_participation_in_analysis,
    save_variable_responses,
    start_participation,
)


class ParticipationAnalysisInclusionServiceTests(TestCase):
    """Verify secure, atomic review of the aggregate-analysis set."""

    @classmethod
    def setUpTestData(cls):
        user_model = get_user_model()
        cls.owner = user_model.objects.create_user(
            email="analysis-review-owner@example.com",
            password="a-secure-test-password",
            first_name="Review",
            last_name="Owner",
        )
        cls.other = user_model.objects.create_user(
            email="analysis-review-other@example.com",
            password="a-secure-test-password",
            first_name="Other",
            last_name="Researcher",
        )
        cls.experiment = Experiment.objects.create(
            researcher=cls.owner,
            name="Analysis inclusion service",
            status=ExperimentStatus.ACTIVE,
            activation_date=timezone.now(),
            practice_attempts=1,
            official_attempts=3,
            min_wait_time_ms=1000,
            max_wait_time_ms=3000,
        )
        cls.other_experiment = Experiment.objects.create(
            researcher=cls.owner,
            name="Other analysis inclusion service",
            status=ExperimentStatus.ACTIVE,
            activation_date=timezone.now(),
            practice_attempts=1,
            official_attempts=3,
            min_wait_time_ms=1000,
            max_wait_time_ms=3000,
        )

    def create_completed(self, *, included=True, experiment=None):
        now = timezone.now()
        return Participation.objects.create(
            experiment=experiment or self.experiment,
            start_time=now - timedelta(minutes=1),
            end_time=now,
            status=ParticipationStatus.COMPLETED,
            included=included,
            exclusion_reason=(
                None if included else MANUAL_EXCLUSION_REASON
            ),
        )

    def test_exclude_and_reinclude_preserve_data_and_create_traceable_audit(self):
        participation = self.create_completed()
        original_end_time = participation.end_time

        excluded = exclude_participation_from_analysis(
            experiment=self.experiment,
            participation=participation,
            actor=self.owner,
        )

        self.assertFalse(excluded.included)
        self.assertEqual(excluded.exclusion_reason, MANUAL_EXCLUSION_REASON)
        self.assertEqual(excluded.end_time, original_end_time)
        exclude_event = AuditEvent.objects.get()
        self.assertEqual(exclude_event.action, AuditAction.EXPERIMENT_UPDATED)
        self.assertEqual(exclude_event.actor, self.owner)
        self.assertEqual(exclude_event.experiment, self.experiment)
        self.assertEqual(exclude_event.participation, participation)
        self.assertEqual(
            exclude_event.metadata,
            {
                "change_type": "PARTICIPATION_EXCLUDED",
                "previous_included": True,
                "new_included": False,
            },
        )

        reincluded = include_participation_in_analysis(
            experiment=self.experiment,
            participation=participation,
            actor=self.owner,
        )

        self.assertTrue(reincluded.included)
        self.assertIsNone(reincluded.exclusion_reason)
        self.assertEqual(AuditEvent.objects.count(), 2)
        self.assertEqual(
            AuditEvent.objects.first().metadata["change_type"],
            "PARTICIPATION_REINCLUDED",
        )

    def test_repeating_current_state_does_not_write_or_audit(self):
        included = self.create_completed(included=True)
        excluded = self.create_completed(included=False)

        include_participation_in_analysis(
            experiment=self.experiment,
            participation=included,
            actor=self.owner,
        )
        exclude_participation_from_analysis(
            experiment=self.experiment,
            participation=excluded,
            actor=self.owner,
        )

        self.assertFalse(AuditEvent.objects.exists())

    def test_incomplete_participation_is_rejected_without_audit(self):
        participation = Participation.objects.create(
            experiment=self.experiment
        )

        with self.assertRaises(ValidationError):
            exclude_participation_from_analysis(
                experiment=self.experiment,
                participation=participation,
                actor=self.owner,
            )

        participation.refresh_from_db()
        self.assertFalse(participation.included)
        self.assertFalse(AuditEvent.objects.exists())

    def test_foreign_researcher_is_rejected_without_audit(self):
        participation = self.create_completed()

        with self.assertRaises(PermissionDenied):
            exclude_participation_from_analysis(
                experiment=self.experiment,
                participation=participation,
                actor=self.other,
            )

        self.assertFalse(AuditEvent.objects.exists())

    def test_participation_from_another_experiment_is_rejected(self):
        participation = self.create_completed(
            experiment=self.other_experiment
        )

        with self.assertRaises(ValidationError):
            exclude_participation_from_analysis(
                experiment=self.experiment,
                participation=participation,
                actor=self.owner,
            )

        self.assertTrue(participation.included)
        self.assertFalse(AuditEvent.objects.exists())

    def test_consolidated_and_archived_experiments_are_immutable(self):
        participation = self.create_completed()

        for status in (
            ExperimentStatus.CONSOLIDATED,
            ExperimentStatus.ARCHIVED,
        ):
            with self.subTest(status=status):
                Experiment.objects.filter(pk=self.experiment.pk).update(
                    status=status
                )
                self.experiment.refresh_from_db()
                with self.assertRaises(ValidationError):
                    exclude_participation_from_analysis(
                        experiment=self.experiment,
                        participation=participation,
                        actor=self.owner,
                    )

        participation.refresh_from_db()
        self.assertTrue(participation.included)
        self.assertFalse(AuditEvent.objects.exists())

    @patch(
        "participations.services.record_audit_event",
        side_effect=RuntimeError("Audit failed"),
    )
    def test_exclusion_rolls_back_when_audit_fails(self, audit_mock):
        participation = self.create_completed()

        with self.assertRaises(RuntimeError):
            exclude_participation_from_analysis(
                experiment=self.experiment,
                participation=participation,
                actor=self.owner,
            )

        audit_mock.assert_called_once()
        participation.refresh_from_db()
        self.assertTrue(participation.included)
        self.assertIsNone(participation.exclusion_reason)


class ParticipationServiceTests(TestCase):
    @classmethod
    def setUpTestData(cls):
        cls.researcher = get_user_model().objects.create_user(
            email="participation-service@example.com",
            password="a-secure-test-password",
            first_name="Margaret",
            last_name="Hamilton",
        )
        cls.experiment = Experiment.objects.create(
            researcher=cls.researcher,
            name="Participation service test",
            description="Experiment used to test participation lifecycle services.",
            status=ExperimentStatus.ACTIVE,
            activation_date=timezone.now(),
            practice_attempts=2,
            official_attempts=5,
            min_wait_time_ms=1000,
            max_wait_time_ms=3000,
        )

    def request(self, *, user=None, remote_addr="203.0.113.10"):
        request = RequestFactory().post(
            "/public-participation/",
            REMOTE_ADDR=remote_addr,
        )
        request.user = user if user is not None else AnonymousUser()
        return request

    def test_start_creates_participation_with_initial_state(self):
        participation = start_participation(self.experiment)

        self.assertIsNotNone(participation.pk)
        self.assertEqual(participation.experiment, self.experiment)
        self.assertEqual(participation.status, ParticipationStatus.INCOMPLETE)
        self.assertFalse(participation.included)
        self.assertIsNone(participation.end_time)

    def test_start_records_one_anonymous_audit_event_with_relations_and_ip(self):
        participation = start_participation(
            self.experiment,
            request=self.request(user=self.researcher),
        )

        event = AuditEvent.objects.get(
            action=AuditAction.PARTICIPATION_STARTED
        )
        self.assertEqual(event.experiment, self.experiment)
        self.assertEqual(event.participation, participation)
        self.assertIsNone(event.actor)
        self.assertEqual(event.actor_identifier, "")
        self.assertEqual(event.ip_address, "203.0.113.10")

    def test_start_generates_browser_token_automatically(self):
        participation = start_participation(self.experiment)

        self.assertIsInstance(participation.browser_token, uuid.UUID)

    def test_start_accepts_provided_browser_token(self):
        browser_token = uuid.uuid4()

        participation = start_participation(
            self.experiment,
            browser_token=browser_token,
        )

        self.assertEqual(participation.browser_token, browser_token)

    def test_start_does_not_create_analysis_result(self):
        participation = start_participation(self.experiment)

        self.assertFalse(
            AnalysisResult.objects.filter(participation=participation).exists()
        )

    def test_start_rejects_non_active_experiment(self):
        Experiment.objects.filter(pk=self.experiment.pk).update(
            status=ExperimentStatus.DRAFT,
            activation_date=None,
        )

        with self.assertRaises(ExperimentUnavailableError) as context:
            start_participation(self.experiment)

        self.assertEqual(context.exception.reason, "NOT_ACTIVE")
        self.assertFalse(Participation.objects.exists())
        self.assertFalse(AuditEvent.objects.exists())

    def test_start_rejects_expired_experiment(self):
        Experiment.objects.filter(pk=self.experiment.pk).update(
            closing_date=timezone.now() - timedelta(seconds=1),
        )

        with self.assertRaises(ExperimentUnavailableError) as context:
            start_participation(self.experiment)

        self.assertEqual(context.exception.reason, "CLOSED")
        self.assertFalse(Participation.objects.exists())
        self.assertFalse(AuditEvent.objects.exists())

    def test_start_rejects_reached_limit_using_all_started_participations(self):
        Experiment.objects.filter(pk=self.experiment.pk).update(
            participant_limit=1,
        )
        Participation.objects.create(experiment=self.experiment)

        with self.assertRaises(ExperimentUnavailableError) as context:
            start_participation(self.experiment)

        self.assertEqual(
            context.exception.reason,
            "PARTICIPANT_LIMIT_REACHED",
        )
        self.assertEqual(Participation.objects.count(), 1)
        self.assertFalse(AuditEvent.objects.exists())

    @patch(
        "participations.services.record_audit_event",
        side_effect=RuntimeError("Audit persistence failed"),
    )
    def test_start_rolls_back_when_audit_fails(self, audit_mock):
        with self.assertRaises(RuntimeError):
            start_participation(self.experiment)

        audit_mock.assert_called_once()
        self.assertFalse(Participation.objects.exists())

    @patch("participations.services.calculate_analysis_result")
    def test_finish_completes_persists_and_calculates_once(
        self,
        calculate_mock,
    ):
        participation = start_participation(self.experiment)

        returned_participation = finish_participation(participation)

        self.assertIs(returned_participation, participation)
        self.assertEqual(participation.status, ParticipationStatus.COMPLETED)
        self.assertIsNotNone(participation.end_time)
        self.assertTrue(participation.included)
        self.assertIsNone(participation.exclusion_reason)
        calculate_mock.assert_called_once_with(participation)

        persisted = Participation.objects.get(pk=participation.pk)
        self.assertEqual(persisted.status, ParticipationStatus.COMPLETED)
        self.assertEqual(persisted.end_time, participation.end_time)
        self.assertTrue(persisted.included)

        event = AuditEvent.objects.get(
            action=AuditAction.PARTICIPATION_COMPLETED
        )
        self.assertEqual(event.experiment, self.experiment)
        self.assertEqual(event.participation, participation)
        self.assertIsNone(event.actor)

    @patch("participations.services.calculate_analysis_result")
    def test_finish_allows_exclusion_with_reason(self, calculate_mock):
        participation = start_participation(self.experiment)
        exclusion_reason = "Participant did not follow the instructions."

        returned_participation = finish_participation(
            participation,
            included=False,
            exclusion_reason=exclusion_reason,
        )

        self.assertIs(returned_participation, participation)
        self.assertFalse(participation.included)
        self.assertEqual(participation.exclusion_reason, exclusion_reason)
        calculate_mock.assert_called_once_with(participation)

        persisted = Participation.objects.get(pk=participation.pk)
        self.assertFalse(persisted.included)
        self.assertEqual(persisted.exclusion_reason, exclusion_reason)

    @patch("participations.services.calculate_analysis_result")
    def test_finish_rejects_exclusion_without_reason(self, calculate_mock):
        participation = start_participation(self.experiment)

        with self.assertRaises(ValidationError):
            finish_participation(
                participation,
                included=False,
                exclusion_reason=None,
            )

        calculate_mock.assert_not_called()

        participation.refresh_from_db()
        self.assertEqual(
            participation.status,
            ParticipationStatus.INCOMPLETE,
        )
        self.assertIsNone(participation.end_time)
        self.assertFalse(participation.included)
        self.assertFalse(
            AuditEvent.objects.filter(
                action=AuditAction.PARTICIPATION_COMPLETED
            ).exists()
        )

    @patch("participations.services.calculate_analysis_result")
    def test_finish_rejects_included_participation_with_exclusion_reason(
        self,
        calculate_mock,
    ):
        participation = start_participation(self.experiment)

        with self.assertRaises(ValidationError):
            finish_participation(
                participation,
                included=True,
                exclusion_reason="Invalid exclusion reason.",
            )

        calculate_mock.assert_not_called()

        participation.refresh_from_db()
        self.assertEqual(
            participation.status,
            ParticipationStatus.INCOMPLETE,
        )
        self.assertIsNone(participation.end_time)
        self.assertFalse(participation.included)
        self.assertFalse(
            AuditEvent.objects.filter(
                action=AuditAction.PARTICIPATION_COMPLETED
            ).exists()
        )

    @patch("participations.services.calculate_analysis_result")
    def test_repeated_finish_is_idempotent_and_does_not_duplicate_audit(
        self,
        calculate_mock,
    ):
        participation = start_participation(self.experiment)

        first_result = finish_participation(participation)
        original_end_time = participation.end_time
        second_result = finish_participation(participation)

        self.assertIs(first_result, participation)
        self.assertIs(second_result, participation)
        self.assertEqual(participation.end_time, original_end_time)
        calculate_mock.assert_called_once_with(participation)
        self.assertEqual(
            AuditEvent.objects.filter(
                action=AuditAction.PARTICIPATION_COMPLETED,
                participation=participation,
            ).count(),
            1,
        )

    @patch(
        "participations.services.calculate_analysis_result",
        side_effect=RuntimeError("Analysis failed"),
    )
    def test_finish_rolls_back_without_audit_when_analysis_fails(
        self,
        calculate_mock,
    ):
        participation = Participation.objects.create(
            experiment=self.experiment
        )

        with self.assertRaises(RuntimeError):
            finish_participation(participation)

        calculate_mock.assert_called_once()
        participation.refresh_from_db()
        self.assertEqual(
            participation.status,
            ParticipationStatus.INCOMPLETE,
        )
        self.assertIsNone(participation.end_time)
        self.assertFalse(
            AuditEvent.objects.filter(
                action=AuditAction.PARTICIPATION_COMPLETED
            ).exists()
        )

    @patch(
        "participations.services.record_audit_event",
        side_effect=RuntimeError("Audit persistence failed"),
    )
    def test_finish_rolls_back_when_completion_audit_fails(self, audit_mock):
        participation = Participation.objects.create(
            experiment=self.experiment
        )

        with self.assertRaises(RuntimeError):
            finish_participation(participation)

        audit_mock.assert_called_once()
        participation.refresh_from_db()
        self.assertEqual(
            participation.status,
            ParticipationStatus.INCOMPLETE,
        )
        self.assertIsNone(participation.end_time)
        self.assertFalse(AnalysisResult.objects.exists())


class ExperimentAvailabilityServiceTests(TestCase):
    @classmethod
    def setUpTestData(cls):
        researcher = get_user_model().objects.create_user(
            email="availability-service@example.com",
            password="a-secure-test-password",
            first_name="Mary",
            last_name="Jackson",
        )
        cls.experiment = Experiment.objects.create(
            researcher=researcher,
            name="Available public experiment",
            description="Experiment used to test public availability.",
            status=ExperimentStatus.ACTIVE,
            practice_attempts=2,
            official_attempts=5,
            min_wait_time_ms=1000,
            max_wait_time_ms=3000,
        )

    def create_completed_participation(self, **overrides):
        now = timezone.now()
        values = {
            "experiment": self.experiment,
            "start_time": now - timedelta(minutes=1),
            "end_time": now,
            "status": ParticipationStatus.COMPLETED,
            "included": True,
        }
        values.update(overrides)
        return Participation.objects.create(**values)

    def test_active_experiment_without_restrictions_is_available(self):
        self.assertIsNone(
            get_experiment_unavailability_reason(self.experiment)
        )

    def test_non_active_experiment_is_unavailable(self):
        for status in (ExperimentStatus.DRAFT, ExperimentStatus.FINISHED):
            with self.subTest(status=status):
                self.experiment.status = status
                self.assertEqual(
                    get_experiment_unavailability_reason(self.experiment),
                    "NOT_ACTIVE",
                )

    def test_future_activation_is_not_started(self):
        now = timezone.now()
        self.experiment.activation_date = now + timedelta(seconds=1)

        self.assertEqual(
            get_experiment_unavailability_reason(self.experiment, at=now),
            "NOT_STARTED",
        )

    def test_activation_at_current_time_is_available(self):
        now = timezone.now()
        self.experiment.activation_date = now

        self.assertIsNone(
            get_experiment_unavailability_reason(self.experiment, at=now)
        )

    def test_future_closing_date_is_available(self):
        now = timezone.now()
        self.experiment.closing_date = now + timedelta(seconds=1)

        self.assertIsNone(
            get_experiment_unavailability_reason(self.experiment, at=now)
        )

    def test_closing_at_current_time_is_closed(self):
        now = timezone.now()
        self.experiment.closing_date = now

        self.assertEqual(
            get_experiment_unavailability_reason(self.experiment, at=now),
            "CLOSED",
        )

    def test_participant_limit_not_reached_is_available(self):
        self.experiment.participant_limit = 2
        self.create_completed_participation()

        self.assertIsNone(
            get_experiment_unavailability_reason(self.experiment)
        )

    def test_reached_participant_limit_is_unavailable(self):
        self.experiment.participant_limit = 1
        self.create_completed_participation()

        self.assertEqual(
            get_experiment_unavailability_reason(self.experiment),
            "PARTICIPANT_LIMIT_REACHED",
        )

    def test_incomplete_participations_consume_limit(self):
        self.experiment.participant_limit = 1
        Participation.objects.create(experiment=self.experiment)

        self.assertEqual(
            get_experiment_unavailability_reason(self.experiment),
            "PARTICIPANT_LIMIT_REACHED",
        )


class SaveVariableResponsesServiceTests(TestCase):
    
    def test_rejecting_completed_participation_preserves_existing_responses(self):
        variable = self.create_variable(
            name="Age",
            variable_type=VariableType.NUMERIC,
            order=1,
        )
        key = self.field_name(variable)

        save_variable_responses(
            self.participation,
            {key: Decimal("20")},
        )

        self.participation.status = ParticipationStatus.COMPLETED
        self.participation.end_time = timezone.now()
        self.participation.included = True
        self.participation.save()

        with self.assertRaises(ValidationError):
            save_variable_responses(
                self.participation,
                {key: Decimal("30")},
            )

        response = VariableResponse.objects.get(
            participation=self.participation,
            variable=variable,
        )
        self.assertEqual(response.numeric_value, Decimal("20"))
    def test_rejects_completed_participation(self):
        variable = self.create_variable(
            name="Age",
            variable_type=VariableType.NUMERIC,
            order=1,
        )
        self.participation.status = ParticipationStatus.COMPLETED
        self.participation.end_time = timezone.now()
        self.participation.included = True
        self.participation.save()

        with self.assertRaises(ValidationError):
            save_variable_responses(
                self.participation,
                {
                    self.field_name(variable): Decimal("25"),
                },
            )

        self.assertFalse(
            VariableResponse.objects.filter(
                participation=self.participation
            ).exists()
        )
    @classmethod
    def setUpTestData(cls):
        cls.researcher = get_user_model().objects.create_user(
            email="variable-response-service@example.com",
            password="a-secure-test-password",
            first_name="Jean",
            last_name="Bartik",
        )
        cls.experiment = Experiment.objects.create(
            researcher=cls.researcher,
            name="Variable response service test",
            description="Experiment used to test dynamic variable responses.",
            practice_attempts=2,
            official_attempts=5,
            min_wait_time_ms=1000,
            max_wait_time_ms=3000,
        )
        cls.participation = Participation.objects.create(
            experiment=cls.experiment
        )

    def create_variable(self, *, name, variable_type, order):
        return Variable.objects.create(
            experiment=self.experiment,
            name=name,
            type=variable_type,
            order=order,
        )

    def field_name(self, variable):
        return f"variable_{variable.pk}"

    def test_saves_numeric_response(self):
        variable = self.create_variable(
            name="Sleep hours",
            variable_type=VariableType.NUMERIC,
            order=1,
        )

        responses = save_variable_responses(
            self.participation,
            {self.field_name(variable): Decimal("7.50")},
        )

        self.assertEqual(len(responses), 1)
        self.assertEqual(responses[0].numeric_value, Decimal("7.50"))

    def test_saves_boolean_response(self):
        variable = self.create_variable(
            name="Drank coffee",
            variable_type=VariableType.BOOLEAN,
            order=1,
        )

        responses = save_variable_responses(
            self.participation,
            {self.field_name(variable): False},
        )

        self.assertEqual(len(responses), 1)
        self.assertIs(responses[0].boolean_value, False)

    def test_saves_single_choice_response(self):
        variable = self.create_variable(
            name="Dominant hand",
            variable_type=VariableType.SINGLE_CHOICE,
            order=1,
        )
        option = VariableOption.objects.create(
            variable=variable,
            value="Right",
            order=1,
        )

        responses = save_variable_responses(
            self.participation,
            {self.field_name(variable): option},
        )

        self.assertEqual(len(responses), 1)
        self.assertEqual(responses[0].variable_option, option)

    def test_saves_one_response_for_each_variable_type(self):
        numeric = self.create_variable(
            name="Age",
            variable_type=VariableType.NUMERIC,
            order=1,
        )
        boolean = self.create_variable(
            name="Plays video games",
            variable_type=VariableType.BOOLEAN,
            order=2,
        )
        choice = self.create_variable(
            name="Dominant hand",
            variable_type=VariableType.SINGLE_CHOICE,
            order=3,
        )
        option = VariableOption.objects.create(
            variable=choice,
            value="Left",
            order=1,
        )

        save_variable_responses(
            self.participation,
            {
                self.field_name(numeric): Decimal("25"),
                self.field_name(boolean): True,
                self.field_name(choice): option,
            },
        )

        responses = self.participation.variable_responses.all()
        self.assertEqual(responses.count(), 3)
        self.assertEqual(
            set(responses.values_list("variable_id", flat=True)),
            {numeric.pk, boolean.pk, choice.pk},
        )

    def test_replaces_existing_responses_without_duplicates(self):
        variable = self.create_variable(
            name="Coffee cups",
            variable_type=VariableType.NUMERIC,
            order=1,
        )
        key = self.field_name(variable)
        save_variable_responses(
            self.participation,
            {key: Decimal("1")},
        )

        save_variable_responses(
            self.participation,
            {key: Decimal("3")},
        )

        responses = self.participation.variable_responses.all()
        self.assertEqual(responses.count(), 1)
        self.assertEqual(responses.get().numeric_value, Decimal("3"))

    def test_validation_error_rolls_back_replacement(self):
        numeric = self.create_variable(
            name="Age",
            variable_type=VariableType.NUMERIC,
            order=1,
        )
        choice = self.create_variable(
            name="Dominant hand",
            variable_type=VariableType.SINGLE_CHOICE,
            order=2,
        )
        original_option = VariableOption.objects.create(
            variable=choice,
            value="Right",
            order=1,
        )
        original_responses = save_variable_responses(
            self.participation,
            {
                self.field_name(numeric): Decimal("30"),
                self.field_name(choice): original_option,
            },
        )
        original_ids = {response.pk for response in original_responses}

        other_experiment = Experiment.objects.create(
            researcher=self.researcher,
            name="Other variable response experiment",
            official_attempts=3,
            min_wait_time_ms=1000,
            max_wait_time_ms=3000,
        )
        other_variable = Variable.objects.create(
            experiment=other_experiment,
            name="Unrelated choice",
            type=VariableType.SINGLE_CHOICE,
            order=1,
        )
        invalid_option = VariableOption.objects.create(
            variable=other_variable,
            value="Unrelated",
            order=1,
        )

        with self.assertRaises(ValidationError):
            save_variable_responses(
                self.participation,
                {
                    self.field_name(numeric): Decimal("40"),
                    self.field_name(choice): invalid_option,
                },
            )

        persisted = VariableResponse.objects.filter(
            participation=self.participation
        )
        self.assertEqual(persisted.count(), 2)
        self.assertEqual(set(persisted.values_list("pk", flat=True)), original_ids)
        self.assertEqual(
            persisted.get(variable=numeric).numeric_value,
            Decimal("30"),
        )
    include_participation_in_analysis,
