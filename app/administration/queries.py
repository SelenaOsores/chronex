"""Parameterized PostgreSQL read models for functional administration."""

from dataclasses import dataclass
from datetime import datetime

from django.contrib.auth import get_user_model
from django.db import connection

from core.choices import ExperimentStatus, UserRole
from experiments.models import Experiment
from participations.models import Participation


User = get_user_model()


@dataclass(frozen=True)
class ResearcherSummary:
    """Counts of active and inactive researcher accounts."""

    active_researchers: int
    inactive_researchers: int


@dataclass(frozen=True)
class ExperimentSupervisionRow:
    """Read-only experiment projection used by the administrative dashboard."""

    experiment_id: int
    name: str
    status: str
    created_at: datetime
    researcher_first_name: str
    researcher_last_name: str
    researcher_email: str
    participation_count: int

    @property
    def researcher_name(self) -> str:
        """Return the researcher's display name, falling back to email."""

        full_name = (
            f"{self.researcher_first_name} {self.researcher_last_name}"
        ).strip()
        return full_name or self.researcher_email

    @property
    def status_label(self) -> str:
        """Return the translated label for the stored experiment status."""

        return dict(ExperimentStatus.choices).get(self.status, self.status)


def _table_name(model) -> str:
    """Return a safely quoted table identifier from Django model metadata."""

    return connection.ops.quote_name(model._meta.db_table)


def _contains_pattern(value: str) -> str:
    """Build a literal ILIKE contains pattern while preserving parameters."""

    escaped = value.replace("\\", "\\\\").replace("%", "\\%").replace("_", "\\_")
    return f"%{escaped}%"


def get_researcher_summary() -> ResearcherSummary:
    """Return researcher counts through a PostgreSQL-only aggregate read model.

    ``FILTER`` makes the two conditional counts explicit in one SELECT. Domain
    writes remain managed by the ORM and application services.
    """

    user_table = _table_name(User)
    sql = f"""
        SELECT
            COUNT(*) FILTER (
                WHERE role = %s AND is_active = TRUE
            ) AS active_researchers,
            COUNT(*) FILTER (
                WHERE role = %s AND is_active = FALSE
            ) AS inactive_researchers
        FROM {user_table}
    """
    with connection.cursor() as cursor:
        cursor.execute(sql, [UserRole.RESEARCHER, UserRole.RESEARCHER])
        active, inactive = cursor.fetchone()
    return ResearcherSummary(
        active_researchers=active,
        inactive_researchers=inactive,
    )


def get_experiment_status_counts() -> dict[str, int]:
    """Return every experiment status and its count using SQL aggregation."""

    experiment_table = _table_name(Experiment)
    sql = f"""
        SELECT status, COUNT(*) AS total
        FROM {experiment_table}
        GROUP BY status
        ORDER BY status
    """
    with connection.cursor() as cursor:
        cursor.execute(sql)
        stored_counts = dict(cursor.fetchall())
    return {
        status.value: stored_counts.get(status.value, 0)
        for status in ExperimentStatus
    }


def get_experiment_supervision(
    *,
    search: str = "",
    status: str = "",
    limit: int | None = None,
) -> list[ExperimentSupervisionRow]:
    """Return a parameterized administrative experiment supervision read model.

    The query intentionally demonstrates joins and grouped counts over the real
    PostgreSQL schema. It is read-only and does not replace domain persistence.
    """

    experiment_table = _table_name(Experiment)
    user_table = _table_name(User)
    participation_table = _table_name(Participation)
    conditions = []
    parameters: list[object] = []

    if search:
        conditions.append(
            "("
            "e.name ILIKE %s ESCAPE E'\\\\' OR "
            "u.first_name ILIKE %s ESCAPE E'\\\\' OR "
            "u.last_name ILIKE %s ESCAPE E'\\\\' OR "
            "u.email ILIKE %s ESCAPE E'\\\\'"
            ")"
        )
        pattern = _contains_pattern(search)
        parameters.extend([pattern, pattern, pattern, pattern])
    if status:
        conditions.append("e.status = %s")
        parameters.append(status)
    where_clause = f"WHERE {' AND '.join(conditions)}" if conditions else ""

    limit_clause = ""
    if limit is not None:
        if limit < 1:
            raise ValueError("limit must be greater than zero.")
        limit_clause = "LIMIT %s"
        parameters.append(limit)

    # Only trusted, metadata-derived identifiers are interpolated. Every value
    # received by the function is sent separately through cursor parameters.
    sql = f"""
        SELECT
            e.id,
            e.name,
            e.status,
            e.created_at,
            u.first_name,
            u.last_name,
            u.email,
            COUNT(p.id) AS participation_count
        FROM {experiment_table} e
        JOIN {user_table} u
            ON u.id = e.researcher_id
        LEFT JOIN {participation_table} p
            ON p.experiment_id = e.id
        {where_clause}
        GROUP BY
            e.id,
            e.name,
            e.status,
            e.created_at,
            u.id,
            u.first_name,
            u.last_name,
            u.email
        ORDER BY e.created_at DESC, e.id DESC
        {limit_clause}
    """
    with connection.cursor() as cursor:
        cursor.execute(sql, parameters)
        rows = cursor.fetchall()
    return [ExperimentSupervisionRow(*row) for row in rows]
