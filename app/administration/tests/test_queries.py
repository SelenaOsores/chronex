"""PostgreSQL integration tests for administrative SQL read models."""

from datetime import timedelta
from unittest.mock import patch

from django.contrib.auth import get_user_model
from django.db import connection
from django.db.models import Count
from django.test import TestCase
from django.urls import reverse
from django.utils import timezone

from administration.queries import (
    get_experiment_status_counts,
    get_experiment_supervision,
    get_researcher_summary,
)
from core.choices import ExperimentStatus, UserRole
from experiments.models import Experiment
from participations.models import Participation


User = get_user_model()
PASSWORD = "Test-password-sql-497!"


def create_experiment(researcher, name, status=ExperimentStatus.DRAFT):
    """Create the minimum valid experiment needed by the SQL tests."""

    return Experiment.objects.create(
        researcher=researcher,
        name=name,
        description="PostgreSQL administrative read model test.",
        status=status,
        official_attempts=5,
        practice_attempts=2,
        min_wait_time_ms=1000,
        max_wait_time_ms=2000,
    )


class AdministrationSQLQueryTests(TestCase):
    """Exercise the explicit SELECT queries against the official PostgreSQL DB."""

    @classmethod
    def setUpTestData(cls):
        cls.admin_user = User.objects.create_superuser(
            email="admin-sql@example.com",
            password=PASSWORD,
            first_name="Ada",
            last_name="Admin",
        )
        cls.researcher = User.objects.create_user(
            email="rita-sql@example.com",
            password=PASSWORD,
            first_name="Rita",
            last_name="Researcher",
        )
        cls.inactive_researcher = User.objects.create_user(
            email="inactive-sql@example.com",
            password=PASSWORD,
            first_name="Inactive",
            last_name="Researcher",
            is_active=False,
        )
        cls.older_experiment = create_experiment(
            cls.researcher,
            "Older reaction study",
            ExperimentStatus.ACTIVE,
        )
        cls.recent_experiment = create_experiment(
            cls.researcher,
            "Recent reaction study",
        )
        cls.second_draft = create_experiment(
            cls.inactive_researcher,
            "Second draft study",
        )
        now = timezone.now()
        Experiment.objects.filter(pk=cls.older_experiment.pk).update(
            created_at=now - timedelta(days=2)
        )
        Experiment.objects.filter(pk=cls.recent_experiment.pk).update(
            created_at=now
        )
        Experiment.objects.filter(pk=cls.second_draft.pk).update(
            created_at=now - timedelta(days=1)
        )
        cls.older_experiment.refresh_from_db()
        cls.recent_experiment.refresh_from_db()
        cls.second_draft.refresh_from_db()
        Participation.objects.create(experiment=cls.recent_experiment)
        Participation.objects.create(experiment=cls.recent_experiment)

    def test_queries_run_against_postgresql(self):
        self.assertEqual(connection.vendor, "postgresql")

    def test_researcher_summary_counts_roles_and_active_states(self):
        before = (User.objects.count(), Experiment.objects.count())

        summary = get_researcher_summary()

        self.assertEqual(summary.active_researchers, 1)
        self.assertEqual(summary.inactive_researchers, 1)
        self.assertEqual(
            summary.active_researchers,
            User.objects.filter(
                role=UserRole.RESEARCHER,
                is_active=True,
            ).count(),
        )
        self.assertEqual(
            summary.inactive_researchers,
            User.objects.filter(
                role=UserRole.RESEARCHER,
                is_active=False,
            ).count(),
        )
        self.assertEqual(before, (User.objects.count(), Experiment.objects.count()))

    def test_experiment_status_counts_match_orm_and_include_zero_states(self):
        sql_counts = get_experiment_status_counts()
        orm_counts = {
            row["status"]: row["total"]
            for row in Experiment.objects.values("status").annotate(
                total=Count("id")
            )
        }

        self.assertEqual(sql_counts[ExperimentStatus.DRAFT], 2)
        self.assertEqual(sql_counts[ExperimentStatus.ACTIVE], 1)
        self.assertEqual(sql_counts[ExperimentStatus.FINISHED], 0)
        self.assertEqual(
            sql_counts,
            {
                status.value: orm_counts.get(status.value, 0)
                for status in ExperimentStatus
            },
        )

    def test_supervision_joins_owner_and_counts_participations_once(self):
        rows = get_experiment_supervision()
        by_id = {row.experiment_id: row for row in rows}
        recent = by_id[self.recent_experiment.pk]

        self.assertEqual(len(rows), 3)
        self.assertEqual(recent.name, self.recent_experiment.name)
        self.assertEqual(recent.researcher_name, "Rita Researcher")
        self.assertEqual(recent.researcher_email, self.researcher.email)
        self.assertEqual(recent.participation_count, 2)
        self.assertEqual(len([row for row in rows if row.experiment_id == recent.experiment_id]), 1)

    def test_left_join_keeps_experiment_without_participations(self):
        row = next(
            item
            for item in get_experiment_supervision()
            if item.experiment_id == self.older_experiment.pk
        )

        self.assertEqual(row.participation_count, 0)

    def test_supervision_orders_newest_first_and_honours_limit(self):
        rows = get_experiment_supervision(limit=2)

        self.assertEqual(
            [row.experiment_id for row in rows],
            [self.recent_experiment.pk, self.second_draft.pk],
        )

    def test_supervision_filters_by_parameterized_search_and_status(self):
        by_name = get_experiment_supervision(search="Recent reaction")
        by_owner = get_experiment_supervision(search="rita-sql@example.com")
        active = get_experiment_supervision(status=ExperimentStatus.ACTIVE)

        self.assertEqual([row.experiment_id for row in by_name], [self.recent_experiment.pk])
        self.assertCountEqual(
            [row.experiment_id for row in by_owner],
            [self.recent_experiment.pk, self.older_experiment.pk],
        )
        self.assertEqual([row.experiment_id for row in active], [self.older_experiment.pk])

    def test_sql_special_characters_are_literal_and_do_not_change_data(self):
        original_counts = {
            "users": User.objects.count(),
            "experiments": Experiment.objects.count(),
            "participations": Participation.objects.count(),
        }

        for payload in ("' OR 1=1 --", "%_'\";--"):
            with self.subTest(payload=payload):
                self.assertEqual(
                    get_experiment_supervision(search=payload),
                    [],
                )

        self.assertEqual(User.objects.count(), original_counts["users"])
        self.assertEqual(Experiment.objects.count(), original_counts["experiments"])
        self.assertEqual(
            Participation.objects.count(),
            original_counts["participations"],
        )

    def test_search_value_is_sent_separately_from_sql(self):
        payload = "' OR 1=1 --"
        with patch("administration.queries.connection.cursor") as cursor_factory:
            cursor = cursor_factory.return_value.__enter__.return_value
            cursor.fetchall.return_value = []

            get_experiment_supervision(search=payload)

        sql, parameters = cursor.execute.call_args.args
        self.assertNotIn(payload, sql)
        self.assertEqual(len(parameters), 4)
        self.assertTrue(all(payload in parameter for parameter in parameters))

    def test_dashboard_renders_sql_summaries_and_supervision_rows(self):
        self.client.force_login(self.admin_user)

        response = self.client.get(reverse("administration:dashboard"))

        self.assertEqual(response.status_code, 200)
        self.assertEqual(response.context["active_researchers"], 1)
        self.assertEqual(response.context["inactive_researchers"], 1)
        self.assertEqual(response.context["experiment_total"], 3)
        self.assertContains(response, "Supervisión reciente de experimentos")
        self.assertContains(response, self.recent_experiment.name)
        self.assertContains(response, self.researcher.email)

    def test_dashboard_filters_supervision_with_parameterized_sql(self):
        self.client.force_login(self.admin_user)

        response = self.client.get(
            reverse("administration:dashboard"),
            {
                "q": "Recent reaction",
                "status": ExperimentStatus.DRAFT,
            },
        )

        self.assertEqual(response.status_code, 200)
        self.assertContains(response, self.recent_experiment.name)
        self.assertNotContains(response, self.older_experiment.name)

    def test_researcher_remains_forbidden_from_sql_backed_dashboard(self):
        self.client.force_login(self.researcher)

        response = self.client.get(reverse("administration:dashboard"))

        self.assertEqual(response.status_code, 403)
