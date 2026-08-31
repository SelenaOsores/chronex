"""CSV coverage for normalized multiple-choice responses."""

import csv
import io
from datetime import timedelta

from django.contrib.auth import get_user_model
from django.test import TestCase
from django.utils import timezone

from core.choices import ParticipationStatus, VariableType
from experiments.models import Experiment, Variable, VariableOption
from participations.models import Participation, VariableResponseOption

from exports.services import UTF8_BOM, build_participations_csv


class MultipleChoiceExportTests(TestCase):
    def test_multiple_options_share_one_column_in_configured_order(self):
        researcher = get_user_model().objects.create_user(
            email="multiple-export@example.com",
            password="a-secure-test-password",
            first_name="Export",
            last_name="Researcher",
        )
        experiment = Experiment.objects.create(
            researcher=researcher,
            name="Multiple export experiment",
            description="Export multiple selected values.",
            official_attempts=3,
            min_wait_time_ms=1000,
            max_wait_time_ms=2000,
        )
        variable = Variable.objects.create(
            experiment=experiment,
            name="Devices used",
            type=VariableType.MULTIPLE_CHOICE,
            order=1,
        )
        notebook = VariableOption.objects.create(
            variable=variable,
            value="Notebook",
            order=1,
        )
        phone = VariableOption.objects.create(
            variable=variable,
            value="Phone",
            order=2,
        )
        tablet = VariableOption.objects.create(
            variable=variable,
            value="Tablet",
            order=3,
        )
        now = timezone.now()
        participation = Participation.objects.create(
            experiment=experiment,
            start_time=now - timedelta(minutes=2),
            end_time=now,
            status=ParticipationStatus.COMPLETED,
            included=True,
        )
        # The service requires an incomplete participation, so create the
        # normalized rows explicitly to isolate CSV behavior.
        from participations.models import VariableResponse

        response = VariableResponse.objects.create(
            participation=participation,
            variable=variable,
        )
        VariableResponseOption.objects.create(response=response, option=tablet)
        VariableResponseOption.objects.create(response=response, option=notebook)
        VariableResponseOption.objects.create(response=response, option=phone)

        rows = list(
            csv.DictReader(
                io.StringIO(
                    build_participations_csv(experiment).lstrip(UTF8_BOM)
                ),
                delimiter=";",
            )
        )

        self.assertEqual(len(rows), 1)
        self.assertEqual(
            rows[0]["Devices used"],
            "Notebook; Phone; Tablet",
        )
        self.assertEqual(
            [header for header in rows[0] if header == "Devices used"],
            ["Devices used"],
        )
        raw_content = build_participations_csv(experiment)
        self.assertIn('"Notebook; Phone; Tablet"', raw_content)
        self.assertNotIn("variable_", raw_content.splitlines()[0])
