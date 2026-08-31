"""Tests for the human-readable analysis results export."""

import csv
import io
from datetime import timedelta

from django.contrib.auth import get_user_model
from django.test import TestCase
from django.urls import reverse
from django.utils import timezone

from analysis.models import AnalysisResult
from audit.models import AuditAction, AuditEvent
from core.choices import ExperimentStatus, ParticipationStatus, VariableType
from experiments.models import Experiment, Variable, VariableOption
from participations.models import Participation, VariableResponse

from exports.services import (
    analysis_results_export_filename,
    build_analysis_results_csv,
)


class AnalysisResultsExportTests(TestCase):
    @classmethod
    def setUpTestData(cls):
        user_model = get_user_model()
        cls.owner = user_model.objects.create_user(
            email="analysis-export-owner@example.com",
            password="a-secure-test-password",
            first_name="Export",
            last_name="Owner",
        )
        cls.other = user_model.objects.create_user(
            email="analysis-export-other@example.com",
            password="a-secure-test-password",
            first_name="Other",
            last_name="Researcher",
        )

    def setUp(self):
        self.experiment = Experiment.objects.create(
            researcher=self.owner,
            name="Relaci\u00f3n sue\u00f1o y reacci\u00f3n",
            status=ExperimentStatus.FINISHED,
            activation_date=timezone.now() - timedelta(days=2),
            completion_date=timezone.now() - timedelta(days=1),
            practice_attempts=0,
            official_attempts=10,
            min_wait_time_ms=1000,
            max_wait_time_ms=3000,
        )
        self.variable = Variable.objects.create(
            experiment=self.experiment,
            name="Edad",
            type=VariableType.NUMERIC,
            order=1,
        )
        now = timezone.now()
        for value in range(1, 11):
            participation = Participation.objects.create(
                experiment=self.experiment,
                start_time=now - timedelta(minutes=2),
                end_time=now,
                status=ParticipationStatus.COMPLETED,
                included=True,
            )
            AnalysisResult.objects.create(
                participation=participation,
                total_attempts=10,
                valid_attempts=10,
                correct_attempts=value,
                incorrect_attempts=10 - value,
                mean_reaction_time_ms=value * 100,
                median_reaction_time_ms=value * 100,
                standard_deviation_ms=0,
                minimum_reaction_time_ms=value * 100,
                maximum_reaction_time_ms=value * 100,
            )
            VariableResponse.objects.create(
                participation=participation,
                variable=self.variable,
                numeric_value=value,
            )

    def test_service_builds_excel_compatible_readable_sections(self):
        content = build_analysis_results_csv(self.experiment)
        self.assertTrue(content.startswith("\ufeff"))
        self.assertIn("RESULTADOS GENERALES", content)
        self.assertIn("RELACI\u00d3N ENTRE VARIABLES Y RESULTADOS", content)
        self.assertIn("Experimento;Relaci\u00f3n sue\u00f1o y reacci\u00f3n", content)
        self.assertIn("Edad;Num\u00e9rica;Tiempo medio de reacci\u00f3n;Pearson;1", content)
        self.assertIn("Positiva", content)
        self.assertNotIn(self.owner.email, content)
        self.assertNotIn("browser_token", content)

        rows = list(
            csv.reader(io.StringIO(content.removeprefix("\ufeff")), delimiter=";")
        )
        self.assertGreater(len(rows), 10)
        self.assertEqual(rows[0], ["RESULTADOS GENERALES"])

    def test_filename_is_readable_and_stable(self):
        self.assertEqual(
            analysis_results_export_filename(self.experiment),
            "chronex_relacion-sueno-y-reaccion_resultados.csv",
        )

    def test_service_includes_categorical_and_non_exclusive_sections(self):
        multiple = Variable.objects.create(
            experiment=self.experiment,
            name="Dispositivos utilizados",
            type=VariableType.MULTIPLE_CHOICE,
            order=2,
        )
        notebook = VariableOption.objects.create(
            variable=multiple,
            value="Notebook",
            order=1,
        )
        tablet = VariableOption.objects.create(
            variable=multiple,
            value="Tablet",
            order=2,
        )
        participation = Participation.objects.filter(
            experiment=self.experiment
        ).order_by("pk").first()
        response = VariableResponse.objects.create(
            participation=participation,
            variable=multiple,
        )
        response.selected_options.add(notebook, tablet)

        content = build_analysis_results_csv(self.experiment)

        self.assertIn(
            "Variable;Tipo;Categor\u00eda;n;Tiempo medio (ms);Mediana (ms);Precisi\u00f3n",
            content,
        )
        self.assertIn(
            "Dispositivos utilizados;Opci\u00f3n m\u00faltiple;Notebook;1;100;100;10 %",
            content,
        )
        self.assertIn("Las categor\u00edas no son excluyentes", content)

    def test_owner_downloads_report_and_creates_expected_audit_event(self):
        self.client.force_login(self.owner)
        response = self.client.get(
            reverse("exports:analysis_results", args=[self.experiment.pk])
        )
        self.assertEqual(response.status_code, 200)
        self.assertTrue(response.content.startswith(b"\xef\xbb\xbf"))
        self.assertEqual(
            response["Content-Disposition"],
            (
                'attachment; filename="'
                'chronex_relacion-sueno-y-reaccion_resultados.csv"'
            ),
        )
        event = AuditEvent.objects.get()
        self.assertEqual(event.action, AuditAction.EXPORT_GENERATED)
        self.assertEqual(event.actor, self.owner)
        self.assertEqual(event.experiment, self.experiment)
        self.assertEqual(
            event.metadata,
            {"export_type": "analysis_results", "format": "csv"},
        )

    def test_anonymous_and_foreign_user_cannot_export_or_create_audit(self):
        url = reverse("exports:analysis_results", args=[self.experiment.pk])
        self.assertEqual(self.client.get(url).status_code, 302)
        self.client.force_login(self.other)
        self.assertEqual(self.client.get(url).status_code, 404)
        self.assertFalse(AuditEvent.objects.exists())

    def test_draft_experiment_does_not_expose_analysis_export(self):
        self.experiment.status = ExperimentStatus.DRAFT
        self.experiment.activation_date = None
        self.experiment.completion_date = None
        self.experiment.save()
        self.client.force_login(self.owner)

        response = self.client.get(
            reverse("exports:analysis_results", args=[self.experiment.pk])
        )

        self.assertEqual(response.status_code, 404)
        self.assertFalse(AuditEvent.objects.exists())
