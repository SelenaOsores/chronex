"""Tests for CSV export construction services."""

import csv
import io
from datetime import timedelta
from decimal import Decimal

from django.contrib.auth import get_user_model
from django.test import TestCase
from django.utils import timezone

from analysis.models import AnalysisResult
from core.choices import ParticipationStatus, VariableType
from experiments.models import Experiment, Variable, VariableOption
from participations.models import Participation, VariableResponse
from reaction_test.models import AttemptPhase, ReactionAttempt

from exports.services import (
    OFFICIAL_ATTEMPT_HEADERS,
    PARTICIPATION_HEADERS,
    UTF8_BOM,
    build_official_attempts_csv,
    build_participations_csv,
    official_attempts_export_filename,
    participations_export_filename,
)


class ExportServiceTests(TestCase):
    """Exercise CSV filenames, selection, values, and ordering."""

    @classmethod
    def setUpTestData(cls):
        cls.researcher = get_user_model().objects.create_user(
            email="export-services@example.com",
            password="a-secure-test-password",
            first_name="Ada",
            last_name="Lovelace",
        )
        cls.experiment = cls.create_experiment("Export service experiment")
        cls.other_experiment = cls.create_experiment("Other experiment")

        cls.age = Variable.objects.create(
            experiment=cls.experiment,
            name="Age",
            description="Participant age.",
            type=VariableType.NUMERIC,
            order=1,
        )
        cls.plays_games = Variable.objects.create(
            experiment=cls.experiment,
            name="Plays games",
            description="Whether the participant plays games.",
            type=VariableType.BOOLEAN,
            order=2,
        )
        cls.handedness = Variable.objects.create(
            experiment=cls.experiment,
            name="Handedness",
            description="Dominant hand.",
            type=VariableType.SINGLE_CHOICE,
            order=3,
        )
        cls.left_handed = VariableOption.objects.create(
            variable=cls.handedness,
            value="Left",
            order=1,
        )

        start = timezone.now() - timedelta(minutes=10)
        end = timezone.now() - timedelta(minutes=5)
        cls.first_participation = Participation.objects.create(
            experiment=cls.experiment,
            start_time=start,
            end_time=end,
            status=ParticipationStatus.COMPLETED,
            included=True,
        )
        cls.second_participation = Participation.objects.create(
            experiment=cls.experiment,
            start_time=start + timedelta(minutes=1),
            end_time=end + timedelta(minutes=1),
            status=ParticipationStatus.COMPLETED,
            included=True,
        )
        cls.incomplete_participation = Participation.objects.create(
            experiment=cls.experiment,
        )
        cls.other_participation = Participation.objects.create(
            experiment=cls.other_experiment,
        )

        VariableResponse.objects.create(
            participation=cls.first_participation,
            variable=cls.age,
            numeric_value=Decimal("28.00"),
        )
        VariableResponse.objects.create(
            participation=cls.first_participation,
            variable=cls.plays_games,
            boolean_value=True,
        )
        VariableResponse.objects.create(
            participation=cls.first_participation,
            variable=cls.handedness,
            variable_option=cls.left_handed,
        )
        VariableResponse.objects.create(
            participation=cls.second_participation,
            variable=cls.plays_games,
            boolean_value=False,
        )

        AnalysisResult.objects.create(
            participation=cls.first_participation,
            total_attempts=5,
            valid_attempts=4,
            correct_attempts=3,
            incorrect_attempts=1,
            mean_reaction_time_ms=245.5,
            median_reaction_time_ms=240.0,
            standard_deviation_ms=20.5,
            minimum_reaction_time_ms=220,
            maximum_reaction_time_ms=280,
        )

        attempt_start = timezone.now() - timedelta(seconds=2)
        cls.official_second = cls.create_attempt(
            cls.first_participation,
            stimulus_number=2,
            phase=AttemptPhase.OFFICIAL,
            started_at=attempt_start,
            responded_at=attempt_start + timedelta(milliseconds=280),
            reaction_time_ms=280,
            expected_response="RIGHT",
            participant_response="LEFT",
            correct=False,
            is_valid=True,
        )
        cls.official_first = cls.create_attempt(
            cls.first_participation,
            stimulus_number=1,
            phase=AttemptPhase.OFFICIAL,
            started_at=attempt_start,
            responded_at=attempt_start + timedelta(milliseconds=230),
            reaction_time_ms=230,
            expected_response="LEFT",
            participant_response="LEFT",
            correct=True,
            is_valid=True,
        )
        cls.practice_attempt = cls.create_attempt(
            cls.first_participation,
            stimulus_number=1,
            phase=AttemptPhase.PRACTICE,
            started_at=attempt_start,
            responded_at=attempt_start + timedelta(milliseconds=300),
            reaction_time_ms=300,
        )
        cls.other_attempt = cls.create_attempt(
            cls.other_participation,
            stimulus_number=1,
            phase=AttemptPhase.OFFICIAL,
            started_at=attempt_start,
            responded_at=attempt_start + timedelta(milliseconds=260),
            reaction_time_ms=260,
        )

    @classmethod
    def create_experiment(cls, name):
        return Experiment.objects.create(
            researcher=cls.researcher,
            name=name,
            description="Experiment used by export tests.",
            practice_attempts=2,
            official_attempts=5,
            min_wait_time_ms=1000,
            max_wait_time_ms=3000,
        )

    @classmethod
    def create_attempt(cls, participation, **overrides):
        now = timezone.now()
        values = {
            "participation": participation,
            "stimulus_number": 1,
            "expected_response": "LEFT",
            "participant_response": "LEFT",
            "reaction_time_ms": 250,
            "correct": True,
            "started_at": now,
            "responded_at": now + timedelta(milliseconds=250),
            "phase": AttemptPhase.OFFICIAL,
            "is_valid": True,
        }
        values.update(overrides)
        return ReactionAttempt.objects.create(**values)

    @staticmethod
    def read_rows(content):
        return list(
            csv.reader(
                io.StringIO(content.lstrip(UTF8_BOM)),
                delimiter=";",
            )
        )

    @staticmethod
    def read_dict_rows(content):
        return list(
            csv.DictReader(
                io.StringIO(content.lstrip(UTF8_BOM)),
                delimiter=";",
            )
        )

    def test_export_filenames(self):
        self.assertEqual(
            participations_export_filename(self.experiment),
            f"experiment_{self.experiment.pk}_participations.csv",
        )
        self.assertEqual(
            official_attempts_export_filename(self.experiment),
            f"experiment_{self.experiment.pk}_official_attempts.csv",
        )

    def test_participations_csv_has_bom_and_exact_ordered_headers(self):
        content = build_participations_csv(self.experiment)
        rows = self.read_rows(content)

        self.assertTrue(content.startswith(UTF8_BOM))
        self.assertEqual(
            rows[0],
            PARTICIPATION_HEADERS
            + [
                "Age",
                "Plays games",
                "Handedness",
            ],
        )
        self.assertNotIn("browser_token", rows[0])
        self.assertNotIn("experiment_id", rows[0])
        self.assertTrue(
            content.lstrip(UTF8_BOM).startswith("Participaci\u00f3n;Inicio;")
        )

    def test_participations_csv_exports_completed_rows_in_pk_order(self):
        rows = self.read_dict_rows(build_participations_csv(self.experiment))

        self.assertEqual(len(rows), 2)
        self.assertEqual(
            [row["Participaci\u00f3n"] for row in rows],
            [
                str(self.first_participation.pk),
                str(self.second_participation.pk),
            ],
        )
        self.assertNotIn(
            str(self.incomplete_participation.pk),
            [row["Participaci\u00f3n"] for row in rows],
        )

    def test_participations_csv_uses_stored_analysis_and_iso_dates(self):
        rows = self.read_dict_rows(build_participations_csv(self.experiment))
        first = rows[0]

        self.assertEqual(first["Intentos oficiales"], "5")
        self.assertEqual(first["Intentos v\u00e1lidos"], "4")
        self.assertEqual(first["Respuestas correctas"], "3")
        self.assertEqual(first["Tiempo medio de reacci\u00f3n (ms)"], "245.5")
        self.assertEqual(first["Mediana del tiempo de reacci\u00f3n (ms)"], "240.0")
        self.assertEqual(
            first["Inicio"],
            timezone.localtime(self.first_participation.start_time).strftime(
                "%d/%m/%Y %H:%M:%S"
            ),
        )
        self.assertEqual(
            first["Finalizaci\u00f3n"],
            timezone.localtime(self.first_participation.end_time).strftime(
                "%d/%m/%Y %H:%M:%S"
            ),
        )
        self.assertEqual(first["Estado"], "Completada")

    def test_participations_csv_leaves_missing_analysis_values_empty(self):
        rows = self.read_dict_rows(build_participations_csv(self.experiment))
        second = rows[1]

        for field in PARTICIPATION_HEADERS[4:]:
            self.assertEqual(second[field], "")

    def test_participations_csv_serializes_each_dynamic_value(self):
        rows = self.read_dict_rows(build_participations_csv(self.experiment))
        first, second = rows

        self.assertEqual(first["Age"], "28.00")
        self.assertEqual(first["Plays games"], "S\u00ed")
        self.assertEqual(first["Handedness"], "Left")
        self.assertEqual(second["Age"], "")
        self.assertEqual(second["Plays games"], "No")
        self.assertEqual(second["Handedness"], "")

    def test_participations_csv_without_rows_contains_only_headers(self):
        empty_experiment = self.create_experiment("Empty participation export")

        rows = self.read_rows(build_participations_csv(empty_experiment))

        self.assertEqual(rows, [PARTICIPATION_HEADERS])

    def test_dynamic_header_and_spanish_characters_remain_utf8(self):
        variable_name = "Informaci\u00f3n: \u00e1\u00e9\u00ed\u00f3\u00fa\u00f1"
        Variable.objects.create(
            experiment=self.experiment,
            name=variable_name,
            type=VariableType.NUMERIC,
            order=4,
        )

        content = build_participations_csv(self.experiment)
        rows = self.read_rows(content)

        self.assertTrue(content.startswith(UTF8_BOM))
        self.assertIn(variable_name, rows[0])
        self.assertNotIn("variable_", rows[0])

    def test_official_attempts_csv_has_bom_and_exact_headers(self):
        content = build_official_attempts_csv(self.experiment)
        rows = self.read_rows(content)

        self.assertTrue(content.startswith(UTF8_BOM))
        self.assertEqual(rows[0], OFFICIAL_ATTEMPT_HEADERS)
        self.assertNotIn("browser_token", rows[0])

    def test_official_attempts_csv_filters_and_orders_rows(self):
        rows = self.read_dict_rows(build_official_attempts_csv(self.experiment))

        self.assertEqual(len(rows), 2)
        self.assertEqual(
            [row["Intento"] for row in rows],
            [str(self.official_first.pk), str(self.official_second.pk)],
        )
        exported_ids = {row["Intento"] for row in rows}
        self.assertNotIn(str(self.practice_attempt.pk), exported_ids)
        self.assertNotIn(str(self.other_attempt.pk), exported_ids)

    def test_official_attempts_csv_maps_real_model_fields(self):
        rows = self.read_dict_rows(build_official_attempts_csv(self.experiment))
        first = rows[0]

        self.assertEqual(first["Participaci\u00f3n"], str(self.first_participation.pk))
        self.assertEqual(first["N\u00famero de est\u00edmulo"], "1")
        self.assertEqual(first["Respuesta esperada"], "Izquierda")
        self.assertEqual(first["Respuesta recibida"], "Izquierda")
        self.assertEqual(first["Tiempo de reacci\u00f3n (ms)"], "230")
        self.assertEqual(first["Respuesta correcta"], "S\u00ed")
        self.assertEqual(first["Intento v\u00e1lido"], "S\u00ed")
        self.assertEqual(
            first["Fecha y hora"],
            timezone.localtime(self.official_first.responded_at).strftime(
                "%d/%m/%Y %H:%M:%S"
            ),
        )

    def test_official_attempts_csv_without_rows_contains_only_headers(self):
        empty_experiment = self.create_experiment("Empty attempt export")

        rows = self.read_rows(build_official_attempts_csv(empty_experiment))

        self.assertEqual(rows, [OFFICIAL_ATTEMPT_HEADERS])
