"""Pagination and full-dataset regression tests for researcher screens."""

import csv
import io
from datetime import timedelta
from decimal import Decimal

from django.contrib.auth import get_user_model
from django.db import connection
from django.test import TestCase
from django.test.utils import CaptureQueriesContext
from django.urls import reverse
from django.utils import timezone

from analysis.models import AnalysisResult
from audit.models import AuditEvent
from core.choices import ExperimentStatus, ParticipationStatus, VariableType
from participations.models import Participation, VariableResponse
from reaction_test.models import AttemptPhase, ReactionAttempt

from .models import Experiment, Variable


class ExperimentListPaginationTests(TestCase):
    """Paginate current and archived experiments without leaking ownership."""

    @classmethod
    def setUpTestData(cls):
        user_model = get_user_model()
        cls.owner = user_model.objects.create_user(
            email="pagination-owner@example.com",
            password="a-secure-test-password",
            first_name="Pagination",
            last_name="Owner",
        )
        cls.other = user_model.objects.create_user(
            email="pagination-other@example.com",
            password="a-secure-test-password",
            first_name="Pagination",
            last_name="Other",
        )

        cls.current_experiments = cls._create_experiments(
            cls.owner,
            15,
            "Current",
            ExperimentStatus.DRAFT,
        )
        cls.archived_experiments = cls._create_experiments(
            cls.owner,
            23,
            "Archived",
            ExperimentStatus.ARCHIVED,
        )
        cls.foreign_current = cls._create_experiments(
            cls.other,
            2,
            "Foreign current",
            ExperimentStatus.DRAFT,
        )
        cls.foreign_archived = cls._create_experiments(
            cls.other,
            2,
            "Foreign archived",
            ExperimentStatus.ARCHIVED,
        )

    @staticmethod
    def _create_experiments(researcher, amount, prefix, status):
        return Experiment.objects.bulk_create(
            [
                Experiment(
                    researcher=researcher,
                    name=f"{prefix} {index:02d}",
                    description="Pagination test experiment.",
                    status=status,
                    official_attempts=1,
                    min_wait_time_ms=1000,
                    max_wait_time_ms=2000,
                )
                for index in range(amount)
            ]
        )

    def setUp(self):
        self.client.force_login(self.owner)

    def test_dashboard_pages_owned_current_experiments_in_current_order(self):
        expected = list(
            Experiment.objects.filter(researcher=self.owner)
            .exclude(status=ExperimentStatus.ARCHIVED)
            .order_by("-created_at", "-pk")
        )

        first = self.client.get(reverse("experiments:list"))
        second = self.client.get(reverse("experiments:list"), {"page": 2})

        self.assertEqual(len(first.context["experiments"]), 12)
        self.assertEqual(len(second.context["experiments"]), 3)
        self.assertEqual(list(first.context["experiments"]), expected[:12])
        self.assertEqual(list(second.context["experiments"]), expected[12:])
        self.assertNotContains(first, self.foreign_current[0].name)
        self.assertNotContains(first, self.archived_experiments[0].name)
        self.assertTemplateUsed(first, "includes/pagination.html")

    def test_dashboard_handles_invalid_and_out_of_range_pages(self):
        url = reverse("experiments:list")

        self.assertEqual(
            self.client.get(url, {"page": "abc"}).context["page_obj"].number,
            1,
        )
        self.assertEqual(
            self.client.get(url, {"page": -3}).context["page_obj"].number,
            1,
        )
        self.assertEqual(
            self.client.get(url, {"page": 9999}).context["page_obj"].number,
            2,
        )

    def test_pagination_links_preserve_other_query_parameters(self):
        response = self.client.get(
            reverse("experiments:list"),
            {"status": "draft", "page": 1},
        )

        self.assertContains(response, "?status=draft&amp;page=2")
        self.assertNotContains(response, "page=1&amp;page=2")

    def test_archived_experiments_are_paginated_and_isolated(self):
        url = reverse("experiments:archived")
        first = self.client.get(url)
        second = self.client.get(url, {"page": 2})

        self.assertEqual(len(first.context["experiments"]), 20)
        self.assertEqual(len(second.context["experiments"]), 3)
        displayed_ids = {
            experiment.pk
            for response in (first, second)
            for experiment in response.context["experiments"]
        }
        self.assertEqual(
            displayed_ids,
            {experiment.pk for experiment in self.archived_experiments},
        )
        self.assertNotContains(first, self.foreign_archived[0].name)
        self.assertNotContains(first, self.current_experiments[0].name)
        self.assertContains(first, "Mostrando 1–20")
        self.assertContains(first, "de 23 experimentos archivados")
        self.assertTemplateUsed(first, "includes/pagination.html")


class ExperimentResultsPaginationTests(TestCase):
    """Keep the participation table paged and all analysis global."""

    @classmethod
    def setUpTestData(cls):
        user_model = get_user_model()
        cls.owner = user_model.objects.create_user(
            email="results-pagination@example.com",
            password="a-secure-test-password",
            first_name="Results",
            last_name="Pagination",
        )
        cls.experiment = Experiment.objects.create(
            researcher=cls.owner,
            name="Paginated results",
            description="Results pagination regression.",
            status=ExperimentStatus.ACTIVE,
            activation_date=timezone.now() - timedelta(days=1),
            official_attempts=1,
            min_wait_time_ms=1000,
            max_wait_time_ms=2000,
        )
        cls.other_experiment = Experiment.objects.create(
            researcher=cls.owner,
            name="Other results",
            description="Must remain isolated.",
            status=ExperimentStatus.ACTIVE,
            activation_date=timezone.now() - timedelta(days=1),
            official_attempts=1,
            min_wait_time_ms=1000,
            max_wait_time_ms=2000,
        )
        cls.variable = Variable.objects.create(
            experiment=cls.experiment,
            name="Numeric relationship",
            type=VariableType.NUMERIC,
            order=1,
        )

        base_time = timezone.now() - timedelta(hours=2)
        cls.participations = Participation.objects.bulk_create(
            [
                Participation(
                    experiment=cls.experiment,
                    start_time=base_time + timedelta(seconds=index),
                    end_time=base_time + timedelta(seconds=index + 1),
                    status=ParticipationStatus.COMPLETED,
                    included=True,
                )
                for index in range(60)
            ]
        )
        AnalysisResult.objects.bulk_create(
            [
                AnalysisResult(
                    participation=participation,
                    total_attempts=1,
                    valid_attempts=1,
                    correct_attempts=1,
                    incorrect_attempts=0,
                    mean_reaction_time_ms=200 + index,
                    median_reaction_time_ms=200 + index,
                    standard_deviation_ms=0,
                    minimum_reaction_time_ms=200 + index,
                    maximum_reaction_time_ms=200 + index,
                )
                for index, participation in enumerate(cls.participations)
            ]
        )
        ReactionAttempt.objects.bulk_create(
            [
                ReactionAttempt(
                    participation=participation,
                    stimulus_number=1,
                    expected_response="LEFT",
                    participant_response="LEFT",
                    reaction_time_ms=200 + index,
                    correct=True,
                    started_at=base_time,
                    responded_at=(
                        base_time + timedelta(milliseconds=200 + index)
                    ),
                    phase=AttemptPhase.OFFICIAL,
                    is_valid=True,
                )
                for index, participation in enumerate(cls.participations)
            ]
        )
        VariableResponse.objects.bulk_create(
            [
                VariableResponse(
                    participation=participation,
                    variable=cls.variable,
                    numeric_value=Decimal(index + 1),
                )
                for index, participation in enumerate(cls.participations)
            ]
        )
        cls.foreign_participation = Participation.objects.create(
            experiment=cls.other_experiment,
        )

    def setUp(self):
        self.client.force_login(self.owner)

    def results_url(self):
        return reverse("experiments:results", args=[self.experiment.pk])

    def test_three_pages_have_unique_rows_but_identical_global_analysis(self):
        responses = [
            self.client.get(self.results_url(), {"page": page})
            for page in (1, 2, 3)
        ]

        self.assertEqual(
            [len(response.context["participation_rows"]) for response in responses],
            [25, 25, 10],
        )
        displayed_ids = [
            row["participation"].pk
            for response in responses
            for row in response.context["participation_rows"]
        ]
        self.assertEqual(len(displayed_ids), len(set(displayed_ids)))
        self.assertEqual(set(displayed_ids), {p.pk for p in self.participations})
        self.assertNotIn(self.foreign_participation.pk, displayed_ids)

        for response in responses:
            self.assertEqual(response.context["summary"]["total_participations"], 60)
            self.assertEqual(response.context["metrics"], responses[0].context["metrics"])
            self.assertEqual(
                response.context["variable_relationships"],
                responses[0].context["variable_relationships"],
            )
        self.assertEqual(responses[0].context["metrics"]["valid_attempts"], 60)
        self.assertContains(responses[0], "Mostrando 1–25")
        self.assertContains(responses[0], "de 60 participaciones")

    def test_invalid_pages_are_resolved_without_server_errors(self):
        for raw_page, expected in (("abc", 1), (-3, 1), (9999, 3)):
            with self.subTest(page=raw_page):
                response = self.client.get(
                    self.results_url(),
                    {"page": raw_page},
                )
                self.assertEqual(response.status_code, 200)
                self.assertEqual(response.context["page_obj"].number, expected)

    def test_exclusion_from_second_page_preserves_page_and_updates_metrics(self):
        page_two = self.client.get(self.results_url(), {"page": 2})
        participation = page_two.context["participation_rows"][0][
            "participation"
        ]
        AuditEvent.objects.all().delete()

        response = self.client.post(
            reverse(
                "experiments:exclude_participation",
                args=[self.experiment.pk, participation.pk],
            ),
            {"page": 2},
        )

        self.assertRedirects(response, f"{self.results_url()}?page=2")
        participation.refresh_from_db()
        self.assertFalse(participation.included)
        self.assertEqual(AuditEvent.objects.count(), 1)
        refreshed_page = self.client.get(response.url)
        self.assertEqual(refreshed_page.context["page_obj"].number, 2)
        self.assertEqual(
            len(refreshed_page.context["participation_rows"]),
            25,
        )
        self.assertEqual(refreshed_page.context["metrics"]["valid_attempts"], 59)

    def test_csv_exports_are_not_limited_to_visible_page(self):
        participations_response = self.client.get(
            reverse("exports:participations", args=[self.experiment.pk]),
            {"page": 2},
        )
        participation_rows = list(
            csv.DictReader(
                io.StringIO(
                    participations_response.content.decode("utf-8-sig")
                ),
                delimiter=";",
            )
        )
        attempts_response = self.client.get(
            reverse("exports:official_attempts", args=[self.experiment.pk]),
            {"page": 2},
        )
        attempt_rows = list(
            csv.DictReader(
                io.StringIO(attempts_response.content.decode("utf-8-sig")),
                delimiter=";",
            )
        )
        analysis_response = self.client.get(
            reverse("exports:analysis_results", args=[self.experiment.pk]),
            {"page": 2},
        )
        analysis_content = analysis_response.content.decode("utf-8-sig")

        self.assertEqual(len(participation_rows), 60)
        self.assertEqual(len(attempt_rows), 60)
        self.assertIn("Participaciones registradas;60", analysis_content)

    def test_results_query_count_does_not_grow_per_visible_row(self):
        with CaptureQueriesContext(connection) as captured_queries:
            response = self.client.get(self.results_url())
            self.assertEqual(response.status_code, 200)
            list(response.context["participation_rows"])

        self.assertLessEqual(len(captured_queries), 18)
        paginated_queries = [
            query["sql"]
            for query in captured_queries
            if "participations_participation" in query["sql"]
            and "LIMIT 25" in query["sql"]
        ]
        self.assertTrue(paginated_queries)
