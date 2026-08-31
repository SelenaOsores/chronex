"""Tests for the public individual-analysis result view."""

import uuid
from datetime import timedelta

from django.contrib.auth import get_user_model
from django.test import TestCase
from django.urls import reverse
from django.utils import timezone

from core.choices import ParticipationStatus
from experiments.models import Experiment
from participations.models import Participation

from .models import AnalysisResult


class AnalysisResultViewTests(TestCase):
    METRIC_LABELS = {
        "show_average": "Tiempo medio",
        "show_median": "Mediana",
        "show_minimum": "Tiempo mínimo",
        "show_maximum": "Tiempo máximo",
        "show_valid_attempts": "Intentos válidos",
        "show_invalid_attempts": "Intentos inválidos",
    }

    @classmethod
    def setUpTestData(cls):
        cls.researcher = get_user_model().objects.create_user(
            email="analysis-view@example.com",
            password="a-secure-test-password",
            first_name="Dorothy",
            last_name="Vaughan",
        )
        cls.experiment = Experiment.objects.create(
            researcher=cls.researcher,
            name="Analysis view experiment",
            practice_attempts=1,
            official_attempts=2,
            min_wait_time_ms=1000,
            max_wait_time_ms=3000,
            show_average=True,
            show_median=True,
            show_minimum=True,
            show_maximum=True,
            show_valid_attempts=True,
            show_invalid_attempts=True,
        )
        cls.browser_token = uuid.uuid4()
        now = timezone.now()
        cls.participation = Participation.objects.create(
            experiment=cls.experiment,
            browser_token=cls.browser_token,
            start_time=now - timedelta(minutes=2),
            end_time=now,
            status=ParticipationStatus.COMPLETED,
            included=True,
        )
        cls.result = AnalysisResult.objects.create(
            participation=cls.participation,
            total_attempts=2,
            valid_attempts=2,
            correct_attempts=1,
            incorrect_attempts=1,
            mean_reaction_time_ms=400,
            median_reaction_time_ms=400,
            standard_deviation_ms=50,
            minimum_reaction_time_ms=350,
            maximum_reaction_time_ms=450,
        )

    def result_url(self):
        return reverse(
            "analysis:result",
            kwargs={"pk": self.participation.pk},
        )

    def set_browser_session(self, browser_token):
        session = self.client.session
        session["chronex_browser_token"] = str(browser_token)
        session.save()

    def set_visibility_flags(self, **enabled_flags):
        values = {
            field_name: False for field_name in self.METRIC_LABELS
        }
        values.update(enabled_flags)
        Experiment.objects.filter(pk=self.experiment.pk).update(**values)

    def test_owner_can_view_result(self):
        self.set_browser_session(self.browser_token)

        response = self.client.get(self.result_url())

        self.assertEqual(response.status_code, 200)
        self.assertContains(response, "Resultado individual")
        self.assertContains(response, "400,00 ms")

    def test_each_enabled_flag_shows_only_its_metric(self):
        self.set_browser_session(self.browser_token)

        for field_name, visible_label in self.METRIC_LABELS.items():
            with self.subTest(flag=field_name):
                self.set_visibility_flags(**{field_name: True})

                response = self.client.get(self.result_url())

                self.assertContains(response, visible_label)
                for other_field, hidden_label in self.METRIC_LABELS.items():
                    if other_field != field_name:
                        self.assertNotContains(response, hidden_label)

    def test_each_disabled_flag_hides_its_metric(self):
        self.set_browser_session(self.browser_token)

        for field_name, hidden_label in self.METRIC_LABELS.items():
            with self.subTest(flag=field_name):
                values = {
                    other_field: True
                    for other_field in self.METRIC_LABELS
                }
                values[field_name] = False
                Experiment.objects.filter(pk=self.experiment.pk).update(
                    **values
                )

                response = self.client.get(self.result_url())

                self.assertNotContains(response, hidden_label)

    def test_combined_flags_render_only_selected_metrics(self):
        self.set_visibility_flags(
            show_average=True,
            show_maximum=True,
            show_invalid_attempts=True,
        )
        self.set_browser_session(self.browser_token)

        response = self.client.get(self.result_url())

        self.assertContains(response, "Tiempo medio")
        self.assertContains(response, "Tiempo máximo")
        self.assertContains(response, "Intentos inválidos")
        self.assertNotContains(response, "Mediana")
        self.assertNotContains(response, "Tiempo mínimo")
        self.assertNotContains(response, "Intentos válidos")

    def test_all_flags_false_render_valid_completion_without_metrics(self):
        self.set_visibility_flags()
        self.set_browser_session(self.browser_token)

        response = self.client.get(self.result_url())

        self.assertEqual(response.status_code, 200)
        self.assertContains(
            response,
            "La participación finalizó correctamente y sus respuestas fueron registradas.",
        )
        for label in self.METRIC_LABELS.values():
            self.assertNotContains(response, label)
        self.assertNotContains(response, "400,00 ms")

    def test_invalid_attempts_are_total_minus_valid(self):
        self.result.total_attempts = 5
        self.result.valid_attempts = 2
        self.result.correct_attempts = 1
        self.result.incorrect_attempts = 1
        self.result.save()
        self.set_visibility_flags(show_invalid_attempts=True)
        self.set_browser_session(self.browser_token)

        response = self.client.get(self.result_url())

        self.assertEqual(response.context["invalid_attempts"], 3)
        self.assertContains(response, "Intentos inválidos")
        self.assertContains(response, ">3<", html=False)

    def test_visibility_flags_do_not_modify_analysis_result(self):
        original_values = {
            field.name: getattr(self.result, field.name)
            for field in self.result._meta.concrete_fields
            if field.name != "calculated_at"
        }
        self.set_visibility_flags(show_minimum=True, show_median=True)
        self.set_browser_session(self.browser_token)

        self.client.get(self.result_url())

        self.result.refresh_from_db()
        persisted_values = {
            field.name: getattr(self.result, field.name)
            for field in self.result._meta.concrete_fields
            if field.name != "calculated_at"
        }
        self.assertEqual(persisted_values, original_values)

    def test_other_browser_receives_404(self):
        self.set_browser_session(uuid.uuid4())

        self.assertEqual(self.client.get(self.result_url()).status_code, 404)

    def test_missing_browser_session_receives_404(self):
        self.assertEqual(self.client.get(self.result_url()).status_code, 404)
