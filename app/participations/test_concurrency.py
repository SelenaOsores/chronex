"""Real PostgreSQL concurrency tests for participation lifecycle services."""

from concurrent.futures import ThreadPoolExecutor
from queue import Queue
from threading import Barrier, Event
from time import monotonic

from django.contrib.auth import get_user_model
from django.db import (
    close_old_connections,
    connection,
    connections,
    transaction,
)
from django.test import TransactionTestCase
from django.utils import timezone

from analysis.models import AnalysisResult
from audit.models import AuditAction, AuditEvent
from core.choices import ExperimentStatus, ParticipationStatus
from experiments.models import Experiment

from .models import Participation
from .services import (
    ExperimentUnavailableError,
    finish_participation,
    start_participation,
)


class PostgreSQLParticipationConcurrencyTests(TransactionTestCase):
    """Exercise row locking with simultaneous, independent DB connections."""

    reset_sequences = True
    thread_timeout_seconds = 15

    def setUp(self):
        super().setUp()
        if connection.vendor != "postgresql":
            self.skipTest("These tests require PostgreSQL row-level locking.")

        self.researcher = get_user_model().objects.create_user(
            email="concurrency-researcher@example.com",
            password="a-secure-test-password",
            first_name="Concurrency",
            last_name="Researcher",
        )
        self.experiment = Experiment.objects.create(
            researcher=self.researcher,
            name="PostgreSQL concurrency test",
            description="Exercises transactional row locking.",
            status=ExperimentStatus.ACTIVE,
            activation_date=timezone.now(),
            participant_limit=1,
            practice_attempts=1,
            official_attempts=1,
            min_wait_time_ms=100,
            max_wait_time_ms=200,
        )

    def wait_until_backends_are_blocked(self, backend_pids):
        """Confirm both PostgreSQL sessions are waiting on a real DB lock."""

        deadline = monotonic() + self.thread_timeout_seconds
        poll_wait = Event()
        while monotonic() < deadline:
            with connection.cursor() as cursor:
                cursor.execute(
                    """
                    SELECT COUNT(*)
                    FROM pg_stat_activity
                    WHERE pid IN (%s, %s)
                      AND wait_event_type = 'Lock'
                    """,
                    backend_pids,
                )
                blocked_count = cursor.fetchone()[0]
            if blocked_count == len(backend_pids):
                return
            poll_wait.wait(0.01)
        self.fail(
            "Both PostgreSQL worker connections did not reach the expected "
            "lock wait before the timeout."
        )

    def run_workers(self, operation, *, lock_target):
        """Run two operations while both are queued on one database lock."""

        barrier = Barrier(3, timeout=self.thread_timeout_seconds)
        backend_pid_queue = Queue()

        def worker():
            close_old_connections()
            backend_pid = None
            try:
                with connection.cursor() as cursor:
                    cursor.execute("SET lock_timeout = %s", ["10s"])
                    cursor.execute("SELECT pg_backend_pid()")
                    backend_pid = cursor.fetchone()[0]
                prepared_value = operation("prepare")
                backend_pid_queue.put(backend_pid)
                barrier.wait()
                outcome = operation("execute", prepared_value)
            finally:
                connections.close_all()
                connection_closed = connection.connection is None
                if not connection_closed:
                    connections.close_all()
            return {
                "backend_pid": backend_pid,
                "connection_closed": connection_closed,
                "outcome": outcome,
            }

        with ThreadPoolExecutor(max_workers=2) as executor:
            with transaction.atomic():
                lock_target()
                futures = [executor.submit(worker) for _ in range(2)]
                backend_pids = [
                    backend_pid_queue.get(timeout=self.thread_timeout_seconds)
                    for _ in range(2)
                ]
                self.assertEqual(len(set(backend_pids)), 2)
                barrier.wait()
                self.wait_until_backends_are_blocked(backend_pids)
            results = [
                future.result(timeout=self.thread_timeout_seconds)
                for future in futures
            ]

        self.assertEqual(
            len({result["backend_pid"] for result in results}),
            2,
            "Each concurrent operation must use a separate PostgreSQL "
            "connection.",
        )
        self.assertTrue(
            all(result["connection_closed"] for result in results),
            "Each worker must close its thread-local database connection.",
        )
        return results

    def test_last_participant_slot_is_never_oversubscribed(self):
        """Only one concurrent start may consume the experiment's last slot."""

        def operation(stage, prepared_experiment=None):
            if stage == "prepare":
                return Experiment.objects.get(pk=self.experiment.pk)
            try:
                participation = start_participation(prepared_experiment)
            except ExperimentUnavailableError as error:
                return ("rejected", error.reason)
            return ("created", participation.pk)

        results = self.run_workers(
            operation,
            lock_target=lambda: Experiment.objects.select_for_update().get(
                pk=self.experiment.pk
            ),
        )
        outcomes = [result["outcome"] for result in results]

        self.assertEqual(
            sum(outcome[0] == "created" for outcome in outcomes),
            1,
        )
        self.assertEqual(
            sum(
                outcome
                == ("rejected", "PARTICIPANT_LIMIT_REACHED")
                for outcome in outcomes
            ),
            1,
        )
        self.assertEqual(Participation.objects.count(), 1)
        self.assertLessEqual(
            Participation.objects.count(),
            self.experiment.participant_limit,
        )
        participation = Participation.objects.get()
        self.assertEqual(participation.status, ParticipationStatus.INCOMPLETE)
        self.assertFalse(participation.included)
        self.assertEqual(
            AuditEvent.objects.filter(
                action=AuditAction.PARTICIPATION_STARTED,
                experiment=self.experiment,
            ).count(),
            1,
        )

    def test_finishing_same_participation_concurrently_is_idempotent(self):
        """Two finishes produce one completion, result, and audit event."""

        participation = Participation.objects.create(
            experiment=self.experiment,
        )

        def operation(stage, prepared_participation=None):
            if stage == "prepare":
                return Participation.objects.get(pk=participation.pk)
            completed = finish_participation(prepared_participation)
            return (completed.pk, completed.status, completed.end_time)

        results = self.run_workers(
            operation,
            lock_target=lambda: Participation.objects.select_for_update().get(
                pk=participation.pk
            ),
        )
        outcomes = [result["outcome"] for result in results]

        self.assertEqual(
            {outcome[0] for outcome in outcomes},
            {participation.pk},
        )
        self.assertEqual(
            {outcome[1] for outcome in outcomes},
            {ParticipationStatus.COMPLETED},
        )

        participation.refresh_from_db()
        self.assertEqual(participation.status, ParticipationStatus.COMPLETED)
        self.assertIsNotNone(participation.end_time)
        self.assertTrue(participation.included)
        self.assertEqual(
            AnalysisResult.objects.filter(
                participation=participation
            ).count(),
            1,
        )
        self.assertEqual(
            AuditEvent.objects.filter(
                action=AuditAction.PARTICIPATION_COMPLETED,
                participation=participation,
            ).count(),
            1,
        )
