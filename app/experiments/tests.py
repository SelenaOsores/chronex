import uuid
from datetime import timedelta
from unittest.mock import patch

from django.contrib.admin.sites import site
from django.contrib.auth import get_user_model
from django.core.exceptions import PermissionDenied, ValidationError
from django.db import IntegrityError, transaction
from django.test import Client, TestCase
from django.urls import reverse
from django.utils import timezone

from audit.models import AuditAction, AuditEvent
from core.choices import ExperimentStatus, VariableType
from participations.models import Participation
from participations.views import BROWSER_TOKEN_SESSION_KEY

from .forms import ExperimentForm, PublishedExperimentOperationalForm
from .models import (
    CLOSING_DATE_FUTURE_ERROR,
    PARTICIPANT_LIMIT_BELOW_COUNT_ERROR,
    PUBLISHED_CLOSING_DATE_EXTENSION_ERROR,
    PUBLISHED_PARTICIPANT_LIMIT_INCREASE_ERROR,
    Experiment,
    Variable,
    VariableOption,
)
from .services import (
    create_variable,
    create_variable_option,
    create_experiment,
    delete_variable,
    delete_variable_option,
    finish_experiment,
    publish_experiment,
    update_experiment,
    update_published_experiment_operations,
    update_variable,
    update_variable_option,
)


class ExperimentModelTests(TestCase):
    @classmethod
    def setUpTestData(cls):
        cls.researcher = get_user_model().objects.create_user(
            email="researcher@example.com",
            password="a-secure-test-password",
            first_name="Grace",
            last_name="Hopper",
        )

    def create_experiment(self, **overrides):
        values = {
            "researcher": self.researcher,
            "name": "Visual reaction test",
            "description": "Base experiment for model tests.",
            "official_attempts": 10,
            "practice_attempts": 2,
            "min_wait_time_ms": 1000,
            "max_wait_time_ms": 3000,
        }
        values.update(overrides)
        return Experiment.objects.create(**values)

    def test_experiment_defaults_and_string_representation(self):
        experiment = self.create_experiment()

        self.assertEqual(experiment.status, ExperimentStatus.DRAFT)
        self.assertEqual(str(experiment), "Visual reaction test (Borrador)")
        self.assertIsNotNone(experiment.public_token)

    def test_experiment_rejects_invalid_wait_range(self):
        experiment = Experiment(
            researcher=self.researcher,
            name="Invalid wait range",
            official_attempts=5,
            practice_attempts=0,
            min_wait_time_ms=3000,
            max_wait_time_ms=1000,
        )

        with self.assertRaises(ValidationError):
            experiment.full_clean()

    def test_full_clean_rejects_past_closing_date(self):
        experiment = Experiment(
            researcher=self.researcher,
            name="Past closing date",
            description="Invalid date model test.",
            closing_date=timezone.now() - timedelta(days=1),
            official_attempts=5,
            practice_attempts=0,
            min_wait_time_ms=1000,
            max_wait_time_ms=3000,
        )

        with self.assertRaises(ValidationError) as context:
            experiment.full_clean()

        self.assertEqual(
            context.exception.message_dict["closing_date"],
            ["La fecha de cierre debe ser posterior al momento actual."],
        )

    def test_full_clean_normalizes_naive_future_closing_date(self):
        naive_future = (
            timezone.localtime(timezone.now() + timedelta(days=1))
            .replace(tzinfo=None)
        )
        experiment = Experiment(
            researcher=self.researcher,
            name="Naive future closing date",
            description="Timezone normalization model test.",
            closing_date=naive_future,
            official_attempts=5,
            practice_attempts=0,
            min_wait_time_ms=1000,
            max_wait_time_ms=3000,
        )

        experiment.full_clean()

        self.assertTrue(timezone.is_aware(experiment.closing_date))

    def test_experiment_database_constraints(self):
        with self.assertRaises(ValidationError):
            self.create_experiment(name="No official attempts", official_attempts=0)

    def test_variables_are_unique_by_name_and_order_per_experiment(self):
        experiment = self.create_experiment()
        Variable.objects.create(
            experiment=experiment,
            name="Sleep hours",
            type=VariableType.NUMERIC,
            order=1,
        )

        with self.assertRaises(IntegrityError), transaction.atomic():
            Variable.objects.create(
                experiment=experiment,
                name="Sleep hours",
                type=VariableType.BOOLEAN,
                order=2,
            )

        with self.assertRaises(IntegrityError), transaction.atomic():
            Variable.objects.create(
                experiment=experiment,
                name="Coffee consumption",
                type=VariableType.BOOLEAN,
                order=1,
            )

    def test_options_are_unique_and_only_allowed_for_single_choice(self):
        experiment = self.create_experiment()
        variable = Variable.objects.create(
            experiment=experiment,
            name="Coffee frequency",
            type=VariableType.SINGLE_CHOICE,
            order=1,
        )
        option = VariableOption.objects.create(variable=variable, value="Daily", order=1)

        self.assertEqual(str(option), "Coffee frequency - Daily")

        with self.assertRaises(ValidationError):
            VariableOption.objects.create(variable=variable, value="Daily", order=2)

        numeric_variable = Variable.objects.create(
            experiment=experiment,
            name="Age",
            type=VariableType.NUMERIC,
            order=2,
        )
        invalid_option = VariableOption(variable=numeric_variable, value="18", order=1)
        with self.assertRaises(ValidationError):
            invalid_option.full_clean()

    def test_models_are_registered_in_admin(self):
        self.assertIn(Experiment, site._registry)
        self.assertIn(Variable, site._registry)
        self.assertIn(VariableOption, site._registry)


class ExperimentAdminReadOnlyTests(TestCase):
    @classmethod
    def setUpTestData(cls):
        user_model = get_user_model()
        cls.admin = user_model.objects.create_superuser(
            email="readonly-admin@example.com",
            password="a-secure-test-password",
            first_name="Readonly",
            last_name="Admin",
        )
        cls.researcher = user_model.objects.create_user(
            email="readonly-researcher@example.com",
            password="a-secure-test-password",
            first_name="Readonly",
            last_name="Researcher",
        )
        cls.experiment = Experiment.objects.create(
            researcher=cls.researcher,
            name="Read-only admin experiment",
            description="Visible but not editable from Django Admin.",
            practice_attempts=2,
            official_attempts=5,
            min_wait_time_ms=1000,
            max_wait_time_ms=3000,
        )
        Participation.objects.create(experiment=cls.experiment)

    def setUp(self):
        self.client.force_login(self.admin)
        self.model_admin = site._registry[Experiment]

    def test_model_admin_denies_all_write_permissions(self):
        self.assertFalse(self.model_admin.has_add_permission(None))
        self.assertFalse(
            self.model_admin.has_change_permission(
                None,
                self.experiment,
            )
        )
        self.assertFalse(
            self.model_admin.has_delete_permission(
                None,
                self.experiment,
            )
        )
        self.assertIsNone(self.model_admin.actions)

    def test_all_experiment_fields_are_read_only(self):
        model_fields = {
            field.name
            for field in Experiment._meta.fields
        }

        self.assertTrue(
            model_fields.issubset(
                set(self.model_admin.readonly_fields)
            )
        )
        self.assertIn(
            "participation_count",
            self.model_admin.readonly_fields,
        )

    def test_add_and_delete_admin_routes_are_forbidden(self):
        add_response = self.client.get(
            reverse("admin:experiments_experiment_add")
        )
        delete_response = self.client.get(
            reverse(
                "admin:experiments_experiment_delete",
                args=[self.experiment.pk],
            )
        )

        self.assertEqual(add_response.status_code, 403)
        self.assertEqual(delete_response.status_code, 403)

    def test_change_route_is_read_only_and_post_cannot_modify(self):
        change_url = reverse(
            "admin:experiments_experiment_change",
            args=[self.experiment.pk],
        )

        get_response = self.client.get(change_url)
        post_response = self.client.post(
            change_url,
            {"name": "Forbidden admin update"},
        )

        self.assertEqual(get_response.status_code, 200)
        self.assertFalse(
            get_response.context["has_change_permission"]
        )
        self.assertNotContains(get_response, 'name="_save"')
        self.assertNotContains(get_response, 'name="_continue"')
        self.assertNotContains(get_response, 'name="_addanother"')
        self.assertNotContains(
            get_response,
            reverse(
                "admin:experiments_experiment_delete",
                args=[self.experiment.pk],
            ),
        )
        self.assertEqual(post_response.status_code, 403)
        self.experiment.refresh_from_db()
        self.assertEqual(
            self.experiment.name,
            "Read-only admin experiment",
        )

    def test_changelist_remains_searchable_filterable_and_annotated(self):
        changelist_url = reverse(
            "admin:experiments_experiment_changelist"
        )

        response = self.client.get(changelist_url)
        search_response = self.client.get(
            changelist_url,
            {"q": "readonly-researcher@example.com"},
        )
        filter_response = self.client.get(
            changelist_url,
            {"status": ExperimentStatus.DRAFT},
        )

        self.assertEqual(response.status_code, 200)
        self.assertContains(response, self.experiment.name)
        self.assertContains(response, self.researcher.email)
        result = response.context["cl"].result_list.get(
            pk=self.experiment.pk
        )
        self.assertEqual(result.participant_count, 1)
        self.assertContains(search_response, self.experiment.name)
        self.assertContains(filter_response, self.experiment.name)
        self.assertIn("status", self.model_admin.list_filter)
        self.assertIn(
            "researcher__email",
            self.model_admin.search_fields,
        )


class ExperimentListViewTests(TestCase):
    @classmethod
    def setUpTestData(cls):
        user_model = get_user_model()
        cls.owner = user_model.objects.create_user(
            email="dashboard-owner@example.com",
            password="a-secure-test-password",
            first_name="Dashboard",
            last_name="Owner",
        )
        cls.other_researcher = user_model.objects.create_user(
            email="dashboard-other@example.com",
            password="a-secure-test-password",
            first_name="Other",
            last_name="Researcher",
        )
        cls.staff_user = user_model.objects.create_superuser(
            email="dashboard-admin@example.com",
            password="a-secure-test-password",
            first_name="Dashboard",
            last_name="Admin",
        )

        cls.older_experiment = cls.create_experiment(
            cls.owner,
            "Older owned experiment",
        )
        cls.newer_experiment = cls.create_experiment(
            cls.owner,
            "Newer owned experiment",
            status=ExperimentStatus.ACTIVE,
        )
        cls.other_experiment = cls.create_experiment(
            cls.other_researcher,
            "Experiment belonging to another researcher",
        )

        now = timezone.now()
        Experiment.objects.filter(pk=cls.older_experiment.pk).update(
            created_at=now - timedelta(days=2)
        )
        Experiment.objects.filter(pk=cls.newer_experiment.pk).update(
            created_at=now - timedelta(days=1)
        )
        cls.older_experiment.refresh_from_db()
        cls.newer_experiment.refresh_from_db()

        Participation.objects.create(experiment=cls.newer_experiment)
        Participation.objects.create(experiment=cls.newer_experiment)

    @classmethod
    def create_experiment(cls, researcher, name, **overrides):
        values = {
            "researcher": researcher,
            "name": name,
            "description": "Experiment used by dashboard tests.",
            "practice_attempts": 2,
            "official_attempts": 5,
            "min_wait_time_ms": 1000,
            "max_wait_time_ms": 3000,
        }
        values.update(overrides)
        return Experiment.objects.create(**values)

    def test_anonymous_user_is_redirected_to_login(self):
        list_url = reverse("experiments:list")

        response = self.client.get(list_url)

        self.assertRedirects(
            response,
            f"{reverse('accounts:login')}?next={list_url}",
        )

    def test_view_uses_expected_template(self):
        self.client.force_login(self.owner)

        response = self.client.get(reverse("experiments:list"))

        self.assertEqual(response.status_code, 200)
        self.assertTemplateUsed(
            response,
            "experiments/experiment_list.html",
        )

    def test_authenticated_user_sees_only_owned_experiments(self):
        self.client.force_login(self.owner)

        response = self.client.get(reverse("experiments:list"))

        self.assertContains(response, self.older_experiment.name)
        self.assertContains(response, self.newer_experiment.name)
        self.assertNotContains(response, self.other_experiment.name)
        self.assertEqual(
            list(response.context["experiments"]),
            [self.newer_experiment, self.older_experiment],
        )

    def test_experiments_are_ordered_newest_first(self):
        self.client.force_login(self.owner)

        response = self.client.get(reverse("experiments:list"))

        content = response.content.decode()
        self.assertLess(
            content.index(self.newer_experiment.name),
            content.index(self.older_experiment.name),
        )

    def test_participant_count_is_rendered_from_annotation(self):
        self.client.force_login(self.owner)

        response = self.client.get(reverse("experiments:list"))

        self.assertContains(response, "2 participantes")

    def test_empty_state_is_displayed_without_experiments(self):
        empty_user = get_user_model().objects.create_user(
            email="empty-dashboard@example.com",
            password="a-secure-test-password",
            first_name="Empty",
            last_name="Dashboard",
        )
        self.client.force_login(empty_user)

        response = self.client.get(reverse("experiments:list"))

        self.assertContains(
            response,
            "Todavía no creaste ningún experimento.",
        )
        self.assertContains(response, "Crear el primero")

    def test_authenticated_navbar_links_to_experiment_list(self):
        self.client.force_login(self.owner)

        response = self.client.get(reverse("experiments:list"))

        self.assertContains(
            response,
            f'href="{reverse("experiments:list")}"',
            html=False,
        )

    def test_authenticated_home_links_to_experiment_list(self):
        self.client.force_login(self.owner)

        response = self.client.get(reverse("core:home"))

        self.assertContains(
            response,
            f'href="{reverse("experiments:list")}"',
            html=False,
        )

    def test_admin_link_is_visible_only_to_staff_users(self):
        self.client.force_login(self.owner)
        researcher_response = self.client.get(reverse("experiments:list"))

        self.assertNotContains(
            researcher_response,
            reverse("admin:index"),
        )

    def test_admin_receives_403_for_experiment_list(self):
        self.client.force_login(self.staff_user)

        response = self.client.get(reverse("experiments:list"))

        self.assertEqual(response.status_code, 403)


class ExperimentFormTests(TestCase):
    expected_fields = (
        "name",
        "description",
        "closing_date",
        "participant_limit",
        "practice_attempts",
        "official_attempts",
        "min_wait_time_ms",
        "max_wait_time_ms",
        "minimum_valid_reaction_time_ms",
        "maximum_valid_reaction_time_ms",
        "show_average",
        "show_median",
        "show_minimum",
        "show_maximum",
        "show_valid_attempts",
        "show_invalid_attempts",
    )

    @staticmethod
    def valid_data(**overrides):
        data = {
            "name": "Web experiment",
            "description": "Created through the researcher interface.",
            "closing_date": "",
            "participant_limit": "50",
            "practice_attempts": "2",
            "official_attempts": "5",
            "min_wait_time_ms": "1000",
            "max_wait_time_ms": "3000",
            "minimum_valid_reaction_time_ms": "100",
            "maximum_valid_reaction_time_ms": "1500",
        }
        data.update(overrides)
        return data

    def test_form_includes_only_public_creation_fields(self):
        form = ExperimentForm()

        self.assertEqual(tuple(form.fields), self.expected_fields)
        for excluded_field in (
            "researcher",
            "status",
            "public_token",
            "created_at",
            "updated_at",
            "activation_date",
            "completion_date",
            "consolidation_date",
        ):
            self.assertNotIn(excluded_field, form.fields)

    def test_form_widgets_use_bootstrap(self):
        form = ExperimentForm()

        for field_name, field in form.fields.items():
            with self.subTest(field=field_name):
                expected_class = (
                    "form-check-input"
                    if field_name.startswith("show_")
                    else "form-control"
                )
                self.assertIn(
                    expected_class,
                    field.widget.attrs["class"],
                )

    def test_valid_data_passes_model_validation(self):
        form = ExperimentForm(data=self.valid_data())

        self.assertTrue(form.is_valid(), form.errors)

    def test_invalid_wait_range_returns_field_error(self):
        form = ExperimentForm(
            data=self.valid_data(
                min_wait_time_ms="3000",
                max_wait_time_ms="1000",
            )
        )

        self.assertFalse(form.is_valid())
        self.assertIn("max_wait_time_ms", form.errors)

    def test_empty_closing_date_is_valid(self):
        form = ExperimentForm(data=self.valid_data(closing_date=""))

        self.assertTrue(form.is_valid(), form.errors)
        self.assertIsNone(form.cleaned_data["closing_date"])

    def test_future_closing_date_is_valid_and_aware(self):
        future = timezone.localtime(
            timezone.now() + timedelta(days=1)
        ).strftime("%Y-%m-%dT%H:%M")
        form = ExperimentForm(data=self.valid_data(closing_date=future))

        self.assertTrue(form.is_valid(), form.errors)
        self.assertTrue(
            timezone.is_aware(form.cleaned_data["closing_date"])
        )

    def test_past_closing_date_has_field_error(self):
        past = timezone.localtime(
            timezone.now() - timedelta(days=1)
        ).strftime("%Y-%m-%dT%H:%M")
        form = ExperimentForm(data=self.valid_data(closing_date=past))

        self.assertFalse(form.is_valid())
        self.assertEqual(
            form.errors["closing_date"],
            ["La fecha de cierre debe ser posterior al momento actual."],
        )

    def test_closing_date_equal_to_current_time_is_invalid(self):
        fixed_now = timezone.now().replace(second=0, microsecond=0)
        submitted = timezone.localtime(fixed_now).strftime(
            "%Y-%m-%dT%H:%M"
        )

        with patch("django.utils.timezone.now", return_value=fixed_now):
            form = ExperimentForm(
                data=self.valid_data(closing_date=submitted)
            )
            is_valid = form.is_valid()

        self.assertFalse(is_valid)
        self.assertIn("closing_date", form.errors)

    def test_datetime_widget_has_dynamic_local_minimum(self):
        fixed_now = timezone.now().replace(second=0, microsecond=0)

        with patch("django.utils.timezone.now", return_value=fixed_now):
            form = ExperimentForm()

        minimum = form.fields["closing_date"].widget.attrs["min"]
        self.assertEqual(
            minimum,
            timezone.localtime(fixed_now).strftime("%Y-%m-%dT%H:%M"),
        )
        self.assertRegex(
            minimum,
            r"^\d{4}-\d{2}-\d{2}T\d{2}:\d{2}$",
        )


class PublishedExperimentOperationalFormTests(TestCase):
    @classmethod
    def setUpTestData(cls):
        cls.owner = get_user_model().objects.create_user(
            email="published-form-owner@example.com",
            password="a-secure-test-password",
            first_name="Published",
            last_name="Form",
        )

    def create_experiment(self, **overrides):
        values = {
            "researcher": self.owner,
            "name": "Published form experiment",
            "description": "Published operational form tests.",
            "status": ExperimentStatus.ACTIVE,
            "activation_date": timezone.now(),
            "closing_date": None,
            "participant_limit": None,
            "practice_attempts": 2,
            "official_attempts": 5,
            "min_wait_time_ms": 1000,
            "max_wait_time_ms": 3000,
        }
        values.update(overrides)
        return Experiment.objects.create(**values)

    @staticmethod
    def formatted(value):
        return timezone.localtime(value).strftime("%Y-%m-%dT%H:%M")

    def test_form_contains_only_operational_fields(self):
        form = PublishedExperimentOperationalForm(
            instance=self.create_experiment()
        )

        self.assertEqual(
            tuple(form.fields),
            (
                "closing_date",
                "participant_limit",
                "show_average",
                "show_median",
                "show_minimum",
                "show_maximum",
                "show_valid_attempts",
                "show_invalid_attempts",
            ),
        )
        for excluded_field in (
            "name",
            "description",
            "practice_attempts",
            "official_attempts",
            "min_wait_time_ms",
            "max_wait_time_ms",
            "minimum_valid_reaction_time_ms",
            "maximum_valid_reaction_time_ms",
            "status",
            "researcher",
        ):
            with self.subTest(field=excluded_field):
                self.assertNotIn(excluded_field, form.fields)

    def test_can_set_future_closing_date_when_empty(self):
        experiment = self.create_experiment()
        closing_date = timezone.now() + timedelta(days=2)
        form = PublishedExperimentOperationalForm(
            data={
                "closing_date": self.formatted(closing_date),
                "participant_limit": "",
            },
            instance=experiment,
        )

        self.assertTrue(form.is_valid(), form.errors)

    def test_can_extend_existing_closing_date(self):
        original = timezone.now() + timedelta(days=2)
        experiment = self.create_experiment(closing_date=original)
        extended = original + timedelta(days=3)
        form = PublishedExperimentOperationalForm(
            data={
                "closing_date": self.formatted(extended),
                "participant_limit": "",
            },
            instance=experiment,
        )

        self.assertTrue(form.is_valid(), form.errors)

    def test_cannot_shorten_or_remove_existing_closing_date(self):
        original = timezone.now() + timedelta(days=4)
        experiment = self.create_experiment(closing_date=original)

        for submitted in (
            self.formatted(original - timedelta(days=1)),
            "",
        ):
            with self.subTest(submitted=submitted):
                form = PublishedExperimentOperationalForm(
                    data={
                        "closing_date": submitted,
                        "participant_limit": "",
                    },
                    instance=experiment,
                )

                self.assertFalse(form.is_valid())
                self.assertEqual(
                    form.errors["closing_date"],
                    [PUBLISHED_CLOSING_DATE_EXTENSION_ERROR],
                )

    def test_cannot_set_past_closing_date(self):
        experiment = self.create_experiment()
        form = PublishedExperimentOperationalForm(
            data={
                "closing_date": self.formatted(
                    timezone.now() - timedelta(days=1)
                ),
                "participant_limit": "",
            },
            instance=experiment,
        )

        self.assertFalse(form.is_valid())
        self.assertEqual(
            form.errors["closing_date"],
            [CLOSING_DATE_FUTURE_ERROR],
        )

    def test_can_set_or_increase_participant_limit(self):
        empty_limit_experiment = self.create_experiment()
        existing_limit_experiment = self.create_experiment(
            name="Existing limit",
            participant_limit=20,
        )

        for experiment, submitted in (
            (empty_limit_experiment, "10"),
            (existing_limit_experiment, "30"),
        ):
            with self.subTest(experiment=experiment.pk):
                form = PublishedExperimentOperationalForm(
                    data={
                        "closing_date": "",
                        "participant_limit": submitted,
                    },
                    instance=experiment,
                )

                self.assertTrue(form.is_valid(), form.errors)

    def test_cannot_reduce_or_remove_existing_participant_limit(self):
        experiment = self.create_experiment(participant_limit=20)

        for submitted in ("19", ""):
            with self.subTest(submitted=submitted):
                form = PublishedExperimentOperationalForm(
                    data={
                        "closing_date": "",
                        "participant_limit": submitted,
                    },
                    instance=experiment,
                )

                self.assertFalse(form.is_valid())
                self.assertEqual(
                    form.errors["participant_limit"],
                    [PUBLISHED_PARTICIPANT_LIMIT_INCREASE_ERROR],
                )

    def test_limit_cannot_be_below_existing_participation_count(self):
        experiment = self.create_experiment()
        for _ in range(3):
            Participation.objects.create(experiment=experiment)
        form = PublishedExperimentOperationalForm(
            data={
                "closing_date": "",
                "participant_limit": "2",
            },
            instance=experiment,
        )

        self.assertFalse(form.is_valid())
        self.assertEqual(
            form.errors["participant_limit"],
            [PARTICIPANT_LIMIT_BELOW_COUNT_ERROR],
        )


class ExperimentCreateViewTests(TestCase):
    @classmethod
    def setUpTestData(cls):
        user_model = get_user_model()
        cls.researcher = user_model.objects.create_user(
            email="create-experiment@example.com",
            password="a-secure-test-password",
            first_name="Create",
            last_name="Researcher",
        )
        cls.other_researcher = user_model.objects.create_user(
            email="other-create@example.com",
            password="a-secure-test-password",
            first_name="Other",
            last_name="Researcher",
        )
        cls.admin = user_model.objects.create_superuser(
            email="admin-create@example.com",
            password="a-secure-test-password",
            first_name="Admin",
            last_name="Create",
        )

    @staticmethod
    def valid_data(**overrides):
        data = ExperimentFormTests.valid_data()
        data.update(overrides)
        return data

    def test_anonymous_user_is_redirected_to_login(self):
        create_url = reverse("experiments:create")

        response = self.client.get(create_url)

        self.assertRedirects(
            response,
            f"{reverse('accounts:login')}?next={create_url}",
        )

    def test_authenticated_user_sees_form_template_and_csrf(self):
        self.client.force_login(self.researcher)

        response = self.client.get(reverse("experiments:create"))

        self.assertEqual(response.status_code, 200)
        self.assertTemplateUsed(
            response,
            "experiments/experiment_form.html",
        )
        self.assertIsInstance(response.context["form"], ExperimentForm)
        self.assertContains(response, "Crear experimento")
        self.assertContains(response, "csrfmiddlewaretoken")
        self.assertNotContains(response, 'name="researcher"')

    def test_admin_receives_403_for_experiment_create(self):
        self.client.force_login(self.admin)

        response = self.client.get(reverse("experiments:create"))

        self.assertEqual(response.status_code, 403)

    def test_invalid_post_preserves_data_and_creates_nothing(self):
        self.client.force_login(self.researcher)

        response = self.client.post(
            reverse("experiments:create"),
            self.valid_data(
                name="Invalid retained name",
                official_attempts="0",
            ),
        )

        self.assertEqual(response.status_code, 200)
        self.assertContains(response, "Invalid retained name")
        self.assertTrue(response.context["form"].errors)
        self.assertFalse(Experiment.objects.exists())
        self.assertFalse(AuditEvent.objects.exists())

    def test_past_closing_date_preserves_form_and_creates_nothing(self):
        self.client.force_login(self.researcher)
        past = timezone.localtime(
            timezone.now() - timedelta(days=1)
        ).strftime("%Y-%m-%dT%H:%M")

        response = self.client.post(
            reverse("experiments:create"),
            self.valid_data(
                name="Retained past date experiment",
                closing_date=past,
            ),
        )

        self.assertEqual(response.status_code, 200)
        self.assertContains(response, "Retained past date experiment")
        self.assertContains(
            response,
            "La fecha de cierre debe ser posterior al momento actual.",
        )
        self.assertIn("closing_date", response.context["form"].errors)
        self.assertFalse(Experiment.objects.exists())
        self.assertFalse(AuditEvent.objects.exists())

    def test_future_closing_date_creates_experiment(self):
        self.client.force_login(self.researcher)
        future = timezone.localtime(
            timezone.now() + timedelta(days=1)
        ).replace(second=0, microsecond=0)

        response = self.client.post(
            reverse("experiments:create"),
            self.valid_data(
                closing_date=future.strftime("%Y-%m-%dT%H:%M"),
            ),
        )

        self.assertRedirects(response, reverse("experiments:list"))
        experiment = Experiment.objects.get()
        self.assertEqual(
            experiment.closing_date,
            future.astimezone(timezone.get_current_timezone()),
        )

    def test_empty_closing_date_still_creates_experiment(self):
        self.client.force_login(self.researcher)

        response = self.client.post(
            reverse("experiments:create"),
            self.valid_data(closing_date=""),
        )

        self.assertRedirects(response, reverse("experiments:list"))
        self.assertIsNone(Experiment.objects.get().closing_date)

    def test_valid_post_creates_owned_draft_and_redirects(self):
        self.client.force_login(self.researcher)
        payload = self.valid_data(
            name="Created from browser",
            description="Browser creation test.",
            participant_limit="25",
            practice_attempts="3",
            official_attempts="8",
        )

        response = self.client.post(
            reverse("experiments:create"),
            payload,
        )

        experiment = Experiment.objects.get()
        self.assertRedirects(response, reverse("experiments:list"))
        self.assertEqual(experiment.researcher, self.researcher)
        self.assertEqual(experiment.status, ExperimentStatus.DRAFT)
        self.assertEqual(experiment.name, payload["name"])
        self.assertEqual(experiment.description, payload["description"])
        self.assertEqual(experiment.participant_limit, 25)
        self.assertEqual(experiment.practice_attempts, 3)
        self.assertEqual(experiment.official_attempts, 8)

    def test_success_message_is_rendered_after_redirect(self):
        self.client.force_login(self.researcher)

        response = self.client.post(
            reverse("experiments:create"),
            self.valid_data(),
            follow=True,
        )

        self.assertContains(
            response,
            "El experimento se creó correctamente.",
        )

    def test_manipulated_owner_and_status_are_ignored(self):
        self.client.force_login(self.researcher)

        response = self.client.post(
            reverse("experiments:create"),
            self.valid_data(
                researcher=str(self.other_researcher.pk),
                status=ExperimentStatus.ACTIVE,
            ),
        )

        self.assertEqual(response.status_code, 302)
        experiment = Experiment.objects.get()
        self.assertEqual(experiment.researcher, self.researcher)
        self.assertEqual(experiment.status, ExperimentStatus.DRAFT)

    def test_created_experiment_is_visible_only_to_owner(self):
        self.client.force_login(self.researcher)
        experiment_name = "Private dashboard experiment"
        self.client.post(
            reverse("experiments:create"),
            self.valid_data(name=experiment_name),
        )

        owner_response = self.client.get(reverse("experiments:list"))
        self.assertContains(owner_response, experiment_name)

        self.client.force_login(self.other_researcher)
        other_response = self.client.get(reverse("experiments:list"))
        self.assertNotContains(other_response, experiment_name)

    def test_creation_records_expected_audit_event(self):
        self.client.force_login(self.researcher)

        self.client.post(
            reverse("experiments:create"),
            self.valid_data(),
        )

        experiment = Experiment.objects.get()
        event = AuditEvent.objects.get()
        self.assertEqual(event.action, AuditAction.EXPERIMENT_CREATED)
        self.assertEqual(event.actor, self.researcher)
        self.assertEqual(event.actor_identifier, self.researcher.email)
        self.assertEqual(event.experiment, experiment)
        self.assertEqual(event.metadata, {})

    def test_direct_admin_post_returns_403_and_creates_nothing(self):
        self.client.force_login(self.admin)

        response = self.client.post(
            reverse("experiments:create"),
            self.valid_data(name="Forbidden admin experiment"),
        )

        self.assertEqual(response.status_code, 403)
        self.assertFalse(Experiment.objects.exists())
        self.assertFalse(AuditEvent.objects.exists())


class ExperimentClosingDateServiceTests(TestCase):
    @classmethod
    def setUpTestData(cls):
        cls.researcher = get_user_model().objects.create_user(
            email="closing-date-service@example.com",
            password="a-secure-test-password",
            first_name="Closing",
            last_name="Service",
        )

    @staticmethod
    def service_values(researcher, **overrides):
        values = {
            "researcher": researcher,
            "name": "Service closing date",
            "description": "Direct creation service validation.",
            "closing_date": None,
            "participant_limit": 20,
            "practice_attempts": 2,
            "official_attempts": 5,
            "min_wait_time_ms": 1000,
            "max_wait_time_ms": 3000,
            "minimum_valid_reaction_time_ms": 100,
            "maximum_valid_reaction_time_ms": 1500,
        }
        values.update(overrides)
        return values

    def test_direct_creation_service_rejects_past_closing_date(self):
        with self.assertRaises(ValidationError):
            create_experiment(
                **self.service_values(
                    self.researcher,
                    closing_date=timezone.now() - timedelta(days=1),
                )
            )

        self.assertFalse(Experiment.objects.exists())
        self.assertFalse(AuditEvent.objects.exists())


class ExperimentUpdateServiceTests(TestCase):
    @classmethod
    def setUpTestData(cls):
        user_model = get_user_model()
        cls.owner = user_model.objects.create_user(
            email="update-service-owner@example.com",
            password="a-secure-test-password",
            first_name="Service",
            last_name="Owner",
        )
        cls.other_researcher = user_model.objects.create_user(
            email="update-service-other@example.com",
            password="a-secure-test-password",
            first_name="Service",
            last_name="Other",
        )
        cls.admin = user_model.objects.create_superuser(
            email="update-service-admin@example.com",
            password="a-secure-test-password",
            first_name="Service",
            last_name="Admin",
        )

    def setUp(self):
        self.experiment = Experiment.objects.create(
            researcher=self.owner,
            name="Original service name",
            description="Original service description.",
            practice_attempts=2,
            official_attempts=5,
            min_wait_time_ms=1000,
            max_wait_time_ms=3000,
        )

    @staticmethod
    def update_values(**overrides):
        values = {
            "name": "Updated service name",
            "description": "Updated through the service.",
            "closing_date": None,
            "participant_limit": 40,
            "practice_attempts": 3,
            "official_attempts": 8,
            "min_wait_time_ms": 1200,
            "max_wait_time_ms": 3200,
            "minimum_valid_reaction_time_ms": 120,
            "maximum_valid_reaction_time_ms": 1400,
        }
        values.update(overrides)
        return values

    def test_valid_update_preserves_owner_and_records_audit(self):
        result = update_experiment(
            experiment=self.experiment,
            actor=self.owner,
            **self.update_values(),
        )

        self.experiment.refresh_from_db()
        self.assertEqual(result, self.experiment)
        self.assertEqual(self.experiment.name, "Updated service name")
        self.assertEqual(self.experiment.researcher, self.owner)
        event = AuditEvent.objects.get()
        self.assertEqual(event.action, AuditAction.EXPERIMENT_UPDATED)
        self.assertEqual(event.actor, self.owner)
        self.assertEqual(event.experiment, self.experiment)

    def test_service_rejects_admin_actor(self):
        with self.assertRaises(PermissionDenied):
            update_experiment(
                experiment=self.experiment,
                actor=self.admin,
                **self.update_values(),
            )

        self.experiment.refresh_from_db()
        self.assertEqual(self.experiment.name, "Original service name")
        self.assertFalse(AuditEvent.objects.exists())

    def test_service_rejects_non_owner(self):
        with self.assertRaises(PermissionDenied):
            update_experiment(
                experiment=self.experiment,
                actor=self.other_researcher,
                **self.update_values(),
            )

        self.experiment.refresh_from_db()
        self.assertEqual(self.experiment.name, "Original service name")
        self.assertFalse(AuditEvent.objects.exists())

    def test_invalid_data_rolls_back_without_audit(self):
        with self.assertRaises(ValidationError):
            update_experiment(
                experiment=self.experiment,
                actor=self.owner,
                **self.update_values(
                    name="Invalid updated name",
                    min_wait_time_ms=4000,
                    max_wait_time_ms=1000,
                ),
            )

        self.experiment.refresh_from_db()
        self.assertEqual(self.experiment.name, "Original service name")
        self.assertEqual(self.experiment.min_wait_time_ms, 1000)
        self.assertFalse(AuditEvent.objects.exists())

    def test_full_update_service_rejects_published_experiment(self):
        Experiment.objects.filter(pk=self.experiment.pk).update(
            status=ExperimentStatus.ACTIVE,
            activation_date=timezone.now(),
        )
        self.experiment.refresh_from_db()

        with self.assertRaises(PermissionDenied):
            update_experiment(
                experiment=self.experiment,
                actor=self.owner,
                **self.update_values(),
            )

        self.experiment.refresh_from_db()
        self.assertEqual(self.experiment.name, "Original service name")
        self.assertEqual(self.experiment.official_attempts, 5)
        self.assertEqual(self.experiment.status, ExperimentStatus.ACTIVE)
        self.assertFalse(AuditEvent.objects.exists())


class PublishedExperimentOperationalServiceTests(TestCase):
    @classmethod
    def setUpTestData(cls):
        user_model = get_user_model()
        cls.owner = user_model.objects.create_user(
            email="published-service-owner@example.com",
            password="a-secure-test-password",
            first_name="Published",
            last_name="Owner",
        )
        cls.other_researcher = user_model.objects.create_user(
            email="published-service-other@example.com",
            password="a-secure-test-password",
            first_name="Published",
            last_name="Other",
        )
        cls.admin = user_model.objects.create_superuser(
            email="published-service-admin@example.com",
            password="a-secure-test-password",
            first_name="Published",
            last_name="Admin",
        )

    def create_experiment(self, **overrides):
        values = {
            "researcher": self.owner,
            "name": "Published service experiment",
            "description": "Frozen methodological configuration.",
            "status": ExperimentStatus.ACTIVE,
            "activation_date": timezone.now(),
            "closing_date": None,
            "participant_limit": None,
            "practice_attempts": 2,
            "official_attempts": 5,
            "min_wait_time_ms": 1000,
            "max_wait_time_ms": 3000,
        }
        values.update(overrides)
        return Experiment.objects.create(**values)

    def test_can_set_empty_operational_values_and_records_changed_fields(self):
        experiment = self.create_experiment()
        closing_date = timezone.now() + timedelta(days=3)

        result = update_published_experiment_operations(
            experiment=experiment,
            actor=self.owner,
            closing_date=closing_date,
            participant_limit=25,
        )

        experiment.refresh_from_db()
        self.assertEqual(result.pk, experiment.pk)
        self.assertEqual(experiment.closing_date, closing_date)
        self.assertEqual(experiment.participant_limit, 25)
        self.assertEqual(experiment.name, "Published service experiment")
        event = AuditEvent.objects.get()
        self.assertEqual(event.action, AuditAction.EXPERIMENT_UPDATED)
        self.assertEqual(
            event.metadata,
            {"changed_fields": ["closing_date", "participant_limit"]},
        )

    def test_can_only_extend_existing_operational_values(self):
        original_closing_date = timezone.now() + timedelta(days=2)
        experiment = self.create_experiment(
            closing_date=original_closing_date,
            participant_limit=20,
        )
        extended_closing_date = original_closing_date + timedelta(days=3)

        update_published_experiment_operations(
            experiment=experiment,
            actor=self.owner,
            closing_date=extended_closing_date,
            participant_limit=30,
        )

        experiment.refresh_from_db()
        self.assertEqual(
            experiment.closing_date,
            extended_closing_date,
        )
        self.assertEqual(experiment.participant_limit, 30)

    def test_rejects_shortening_removing_or_backdating_closing_date(self):
        original = timezone.now() + timedelta(days=4)

        for submitted, expected_error in (
            (
                original - timedelta(days=1),
                PUBLISHED_CLOSING_DATE_EXTENSION_ERROR,
            ),
            (None, PUBLISHED_CLOSING_DATE_EXTENSION_ERROR),
            (
                timezone.now() - timedelta(days=1),
                PUBLISHED_CLOSING_DATE_EXTENSION_ERROR,
            ),
        ):
            with self.subTest(submitted=submitted):
                experiment = self.create_experiment(
                    name=f"Closing rule {submitted}",
                    closing_date=original,
                )

                with self.assertRaises(ValidationError) as context:
                    update_published_experiment_operations(
                        experiment=experiment,
                        actor=self.owner,
                        closing_date=submitted,
                        participant_limit=None,
                    )

                self.assertEqual(
                    context.exception.message_dict["closing_date"],
                    [expected_error],
                )
                experiment.refresh_from_db()
                self.assertEqual(experiment.closing_date, original)

        self.assertFalse(AuditEvent.objects.exists())

    def test_rejects_new_past_closing_date(self):
        experiment = self.create_experiment()

        with self.assertRaises(ValidationError) as context:
            update_published_experiment_operations(
                experiment=experiment,
                actor=self.owner,
                closing_date=timezone.now() - timedelta(days=1),
                participant_limit=None,
            )

        self.assertEqual(
            context.exception.message_dict["closing_date"],
            [CLOSING_DATE_FUTURE_ERROR],
        )
        self.assertFalse(AuditEvent.objects.exists())

    def test_rejects_reducing_or_removing_participant_limit(self):
        for submitted in (19, None):
            with self.subTest(submitted=submitted):
                experiment = self.create_experiment(
                    name=f"Limit rule {submitted}",
                    participant_limit=20,
                )

                with self.assertRaises(ValidationError) as context:
                    update_published_experiment_operations(
                        experiment=experiment,
                        actor=self.owner,
                        closing_date=None,
                        participant_limit=submitted,
                    )

                self.assertEqual(
                    context.exception.message_dict["participant_limit"],
                    [PUBLISHED_PARTICIPANT_LIMIT_INCREASE_ERROR],
                )
                experiment.refresh_from_db()
                self.assertEqual(experiment.participant_limit, 20)

        self.assertFalse(AuditEvent.objects.exists())

    def test_rejects_limit_below_all_existing_participations(self):
        experiment = self.create_experiment()
        for _ in range(3):
            Participation.objects.create(experiment=experiment)

        with self.assertRaises(ValidationError) as context:
            update_published_experiment_operations(
                experiment=experiment,
                actor=self.owner,
                closing_date=None,
                participant_limit=2,
            )

        self.assertEqual(
            context.exception.message_dict["participant_limit"],
            [PARTICIPANT_LIMIT_BELOW_COUNT_ERROR],
        )
        experiment.refresh_from_db()
        self.assertIsNone(experiment.participant_limit)
        self.assertFalse(AuditEvent.objects.exists())

    def test_no_change_creates_no_audit_event(self):
        closing_date = timezone.now() + timedelta(days=2)
        experiment = self.create_experiment(
            closing_date=closing_date,
            participant_limit=20,
        )

        update_published_experiment_operations(
            experiment=experiment,
            actor=self.owner,
            closing_date=closing_date,
            participant_limit=20,
        )

        self.assertFalse(AuditEvent.objects.exists())

    def test_rejects_finalized_states_and_recent_concurrent_transition(self):
        for status in (
            ExperimentStatus.FINISHED,
            ExperimentStatus.CONSOLIDATED,
            ExperimentStatus.ARCHIVED,
        ):
            with self.subTest(status=status):
                experiment = self.create_experiment(
                    name=f"Final state {status}"
                )
                Experiment.objects.filter(pk=experiment.pk).update(
                    status=status
                )

                with self.assertRaises(PermissionDenied):
                    update_published_experiment_operations(
                        experiment=experiment,
                        actor=self.owner,
                        closing_date=timezone.now() + timedelta(days=5),
                        participant_limit=30,
                    )

                experiment.refresh_from_db()
                self.assertEqual(experiment.status, status)
                self.assertIsNone(experiment.closing_date)
                self.assertIsNone(experiment.participant_limit)

        self.assertFalse(AuditEvent.objects.exists())

    def test_rejects_admin_and_non_owner_without_audit(self):
        experiment = self.create_experiment()

        for actor in (self.admin, self.other_researcher):
            with self.subTest(actor=actor.email):
                with self.assertRaises(PermissionDenied):
                    update_published_experiment_operations(
                        experiment=experiment,
                        actor=actor,
                        closing_date=timezone.now() + timedelta(days=5),
                        participant_limit=30,
                    )

        experiment.refresh_from_db()
        self.assertIsNone(experiment.closing_date)
        self.assertIsNone(experiment.participant_limit)
        self.assertFalse(AuditEvent.objects.exists())


class ExperimentUpdateViewTests(TestCase):
    @classmethod
    def setUpTestData(cls):
        user_model = get_user_model()
        cls.owner = user_model.objects.create_user(
            email="update-view-owner@example.com",
            password="a-secure-test-password",
            first_name="View",
            last_name="Owner",
        )
        cls.other_researcher = user_model.objects.create_user(
            email="update-view-other@example.com",
            password="a-secure-test-password",
            first_name="View",
            last_name="Other",
        )
        cls.admin = user_model.objects.create_superuser(
            email="update-view-admin@example.com",
            password="a-secure-test-password",
            first_name="View",
            last_name="Admin",
        )

    def setUp(self):
        self.experiment = Experiment.objects.create(
            researcher=self.owner,
            name="Original view name",
            description="Original view description.",
            participant_limit=20,
            practice_attempts=2,
            official_attempts=5,
            min_wait_time_ms=1000,
            max_wait_time_ms=3000,
        )

    def edit_url(self):
        return reverse("experiments:edit", args=[self.experiment.pk])

    @staticmethod
    def valid_data(**overrides):
        data = ExperimentFormTests.valid_data(
            name="Updated from edit view",
            description="Updated view description.",
            participant_limit="35",
            practice_attempts="3",
            official_attempts="7",
        )
        data.update(overrides)
        return data

    def test_anonymous_user_is_redirected_to_login(self):
        response = self.client.get(self.edit_url())

        self.assertRedirects(
            response,
            f"{reverse('accounts:login')}?next={self.edit_url()}",
        )

    def test_admin_receives_403_for_get_and_post(self):
        self.client.force_login(self.admin)

        get_response = self.client.get(self.edit_url())
        post_response = self.client.post(self.edit_url(), self.valid_data())

        self.assertEqual(get_response.status_code, 403)
        self.assertEqual(post_response.status_code, 403)
        self.experiment.refresh_from_db()
        self.assertEqual(self.experiment.name, "Original view name")
        self.assertFalse(AuditEvent.objects.exists())

    def test_owner_sees_precached_form_in_shared_template(self):
        self.client.force_login(self.owner)

        response = self.client.get(self.edit_url())

        self.assertEqual(response.status_code, 200)
        self.assertTemplateUsed(
            response,
            "experiments/experiment_form.html",
        )
        self.assertIsInstance(response.context["form"], ExperimentForm)
        self.assertContains(response, "Editar experimento")
        self.assertContains(
            response,
            '<p class="small text-secondary mb-2">Original view name</p>',
            html=True,
        )
        self.assertContains(response, "Guardar cambios")
        self.assertContains(
            response,
            "Podés modificar la configuración mientras el experimento "
            "permanezca en borrador.",
        )
        self.assertEqual(
            response.context["form"].initial["name"],
            "Original view name",
        )
        self.assertContains(response, "Original view description.")

    def test_other_researcher_receives_404_for_get_without_data_leak(self):
        self.client.force_login(self.other_researcher)

        response = self.client.get(self.edit_url())

        self.assertEqual(response.status_code, 404)
        self.assertNotContains(response, self.experiment.name, status_code=404)
        self.assertFalse(AuditEvent.objects.exists())

    def test_other_researcher_post_returns_404_and_changes_nothing(self):
        self.client.force_login(self.other_researcher)

        response = self.client.post(self.edit_url(), self.valid_data())

        self.assertEqual(response.status_code, 404)
        self.experiment.refresh_from_db()
        self.assertEqual(self.experiment.name, "Original view name")
        self.assertEqual(self.experiment.researcher, self.owner)
        self.assertFalse(AuditEvent.objects.exists())

    def test_valid_post_updates_allowed_fields_and_redirects(self):
        self.client.force_login(self.owner)

        response = self.client.post(self.edit_url(), self.valid_data())

        self.assertRedirects(response, reverse("experiments:list"))
        self.experiment.refresh_from_db()
        self.assertEqual(self.experiment.name, "Updated from edit view")
        self.assertEqual(self.experiment.description, "Updated view description.")
        self.assertEqual(self.experiment.participant_limit, 35)
        self.assertEqual(self.experiment.practice_attempts, 3)
        self.assertEqual(self.experiment.official_attempts, 7)
        self.assertEqual(self.experiment.researcher, self.owner)

    def test_success_message_and_change_appear_on_dashboard(self):
        self.client.force_login(self.owner)

        response = self.client.post(
            self.edit_url(),
            self.valid_data(name="Visible updated experiment"),
            follow=True,
        )

        self.assertContains(
            response,
            "El experimento se actualizó correctamente.",
        )
        self.assertContains(response, "Visible updated experiment")

    def test_invalid_post_preserves_database_and_shows_errors(self):
        self.client.force_login(self.owner)

        response = self.client.post(
            self.edit_url(),
            self.valid_data(
                name="Invalid attempted update",
                min_wait_time_ms="4000",
                max_wait_time_ms="1000",
            ),
        )

        self.assertEqual(response.status_code, 200)
        self.assertTrue(response.context["form"].errors)
        self.assertContains(response, "Invalid attempted update")
        self.experiment.refresh_from_db()
        self.assertEqual(self.experiment.name, "Original view name")
        self.assertFalse(AuditEvent.objects.exists())

    def test_new_past_closing_date_is_rejected_and_original_is_preserved(self):
        original_closing_date = timezone.now() + timedelta(days=2)
        Experiment.objects.filter(pk=self.experiment.pk).update(
            closing_date=original_closing_date
        )
        self.client.force_login(self.owner)
        past = timezone.localtime(
            timezone.now() - timedelta(days=1)
        ).strftime("%Y-%m-%dT%H:%M")

        response = self.client.post(
            self.edit_url(),
            self.valid_data(
                name="Rejected past date update",
                closing_date=past,
            ),
        )

        self.assertEqual(response.status_code, 200)
        self.assertIn("closing_date", response.context["form"].errors)
        self.assertContains(
            response,
            "La fecha de cierre debe ser posterior al momento actual.",
        )
        self.experiment.refresh_from_db()
        self.assertEqual(
            self.experiment.closing_date,
            original_closing_date,
        )
        self.assertEqual(self.experiment.name, "Original view name")
        self.assertFalse(AuditEvent.objects.exists())

    def test_future_closing_date_is_updated(self):
        self.client.force_login(self.owner)
        future = timezone.localtime(
            timezone.now() + timedelta(days=3)
        ).replace(second=0, microsecond=0)

        response = self.client.post(
            self.edit_url(),
            self.valid_data(
                closing_date=future.strftime("%Y-%m-%dT%H:%M"),
            ),
        )

        self.assertRedirects(response, reverse("experiments:list"))
        self.experiment.refresh_from_db()
        self.assertEqual(
            self.experiment.closing_date,
            future.astimezone(timezone.get_current_timezone()),
        )

    def test_unchanged_historical_closing_date_allows_other_edits(self):
        historical_date = timezone.now() - timedelta(days=2)
        Experiment.objects.filter(pk=self.experiment.pk).update(
            closing_date=historical_date
        )
        self.client.force_login(self.owner)

        response = self.client.post(
            self.edit_url(),
            self.valid_data(
                name="Historical experiment renamed",
                closing_date=timezone.localtime(
                    historical_date
                ).strftime("%Y-%m-%dT%H:%M"),
            ),
        )

        self.assertRedirects(response, reverse("experiments:list"))
        self.experiment.refresh_from_db()
        self.assertEqual(
            self.experiment.name,
            "Historical experiment renamed",
        )
        self.assertEqual(
            self.experiment.closing_date,
            historical_date,
        )
        self.assertEqual(
            AuditEvent.objects.get().action,
            AuditAction.EXPERIMENT_UPDATED,
        )

    def test_manipulated_researcher_is_ignored(self):
        self.client.force_login(self.owner)

        response = self.client.post(
            self.edit_url(),
            self.valid_data(researcher=str(self.other_researcher.pk)),
        )

        self.assertEqual(response.status_code, 302)
        self.experiment.refresh_from_db()
        self.assertEqual(self.experiment.researcher, self.owner)

    def test_valid_update_creates_expected_audit_event(self):
        self.client.force_login(self.owner)

        self.client.post(self.edit_url(), self.valid_data())

        event = AuditEvent.objects.get()
        self.assertEqual(event.action, AuditAction.EXPERIMENT_UPDATED)
        self.assertEqual(event.actor, self.owner)
        self.assertEqual(event.actor_identifier, self.owner.email)
        self.assertEqual(event.experiment, self.experiment)

    def test_dashboard_edit_link_uses_owned_experiment_url(self):
        self.client.force_login(self.owner)

        response = self.client.get(reverse("experiments:list"))

        self.assertContains(
            response,
            f'href="{self.edit_url()}"',
            html=False,
        )


class PublishedExperimentUpdateViewTests(TestCase):
    @classmethod
    def setUpTestData(cls):
        user_model = get_user_model()
        cls.owner = user_model.objects.create_user(
            email="published-view-owner@example.com",
            password="a-secure-test-password",
            first_name="Published",
            last_name="View",
        )
        cls.other_researcher = user_model.objects.create_user(
            email="published-view-other@example.com",
            password="a-secure-test-password",
            first_name="Other",
            last_name="View",
        )

    def setUp(self):
        self.experiment = Experiment.objects.create(
            researcher=self.owner,
            name="Published view experiment",
            description="Methodological values must remain frozen.",
            status=ExperimentStatus.ACTIVE,
            activation_date=timezone.now(),
            closing_date=None,
            participant_limit=None,
            practice_attempts=2,
            official_attempts=5,
            min_wait_time_ms=1000,
            max_wait_time_ms=3000,
            minimum_valid_reaction_time_ms=100,
            maximum_valid_reaction_time_ms=1500,
        )

    def edit_url(self):
        return reverse("experiments:edit", args=[self.experiment.pk])

    @staticmethod
    def formatted(value):
        return timezone.localtime(value).strftime("%Y-%m-%dT%H:%M")

    def post_data(self, **overrides):
        data = {
            "closing_date": "",
            "participant_limit": "",
        }
        data.update(overrides)
        return data

    def test_active_experiment_uses_only_operational_form(self):
        self.client.force_login(self.owner)

        response = self.client.get(self.edit_url())

        self.assertEqual(response.status_code, 200)
        self.assertIsInstance(
            response.context["form"],
            PublishedExperimentOperationalForm,
        )
        self.assertEqual(
            tuple(response.context["form"].fields),
            (
                "closing_date",
                "participant_limit",
                "show_average",
                "show_median",
                "show_minimum",
                "show_maximum",
                "show_valid_attempts",
                "show_invalid_attempts",
            ),
        )
        self.assertContains(
            response,
            "La configuración metodológica quedó bloqueada al publicar "
            "el experimento.",
        )
        self.assertNotContains(response, 'name="name"')
        self.assertNotContains(response, 'name="description"')
        self.assertNotContains(response, 'name="official_attempts"')
        self.assertNotContains(response, 'name="status"')
        self.assertNotContains(response, 'name="researcher"')

    def test_valid_operational_post_updates_and_audits(self):
        self.client.force_login(self.owner)
        closing_date = timezone.now() + timedelta(days=3)

        response = self.client.post(
            self.edit_url(),
            self.post_data(
                closing_date=self.formatted(closing_date),
                participant_limit="25",
            ),
        )

        self.assertRedirects(response, reverse("experiments:list"))
        self.experiment.refresh_from_db()
        self.assertEqual(
            self.experiment.closing_date,
            timezone.localtime(closing_date).replace(
                second=0,
                microsecond=0,
            ),
        )
        self.assertEqual(self.experiment.participant_limit, 25)
        self.assertEqual(self.experiment.status, ExperimentStatus.ACTIVE)
        event = AuditEvent.objects.get()
        self.assertEqual(event.action, AuditAction.EXPERIMENT_UPDATED)
        self.assertEqual(
            event.metadata,
            {"changed_fields": ["closing_date", "participant_limit"]},
        )

    def test_manipulated_post_cannot_change_methodology_owner_or_status(self):
        self.client.force_login(self.owner)

        response = self.client.post(
            self.edit_url(),
            self.post_data(
                participant_limit="30",
                name="Manipulated name",
                description="Manipulated description",
                practice_attempts="99",
                official_attempts="99",
                min_wait_time_ms="1",
                max_wait_time_ms="1",
                minimum_valid_reaction_time_ms="1",
                maximum_valid_reaction_time_ms="1",
                status=ExperimentStatus.DRAFT,
                researcher=str(self.other_researcher.pk),
            ),
        )

        self.assertRedirects(response, reverse("experiments:list"))
        self.experiment.refresh_from_db()
        self.assertEqual(self.experiment.participant_limit, 30)
        self.assertEqual(self.experiment.name, "Published view experiment")
        self.assertEqual(
            self.experiment.description,
            "Methodological values must remain frozen.",
        )
        self.assertEqual(self.experiment.practice_attempts, 2)
        self.assertEqual(self.experiment.official_attempts, 5)
        self.assertEqual(self.experiment.min_wait_time_ms, 1000)
        self.assertEqual(self.experiment.max_wait_time_ms, 3000)
        self.assertEqual(
            self.experiment.minimum_valid_reaction_time_ms,
            100,
        )
        self.assertEqual(
            self.experiment.maximum_valid_reaction_time_ms,
            1500,
        )
        self.assertEqual(self.experiment.status, ExperimentStatus.ACTIVE)
        self.assertEqual(self.experiment.researcher, self.owner)

        participation = Participation.objects.create(
            experiment=self.experiment
        )
        self.assertEqual(participation.experiment.official_attempts, 5)
        self.assertEqual(participation.experiment.min_wait_time_ms, 1000)

    def test_invalid_operational_post_preserves_data_without_audit(self):
        original_closing_date = timezone.now() + timedelta(days=4)
        Experiment.objects.filter(pk=self.experiment.pk).update(
            closing_date=original_closing_date,
            participant_limit=20,
        )
        self.experiment.refresh_from_db()
        self.client.force_login(self.owner)

        response = self.client.post(
            self.edit_url(),
            self.post_data(
                closing_date=self.formatted(
                    original_closing_date - timedelta(days=1)
                ),
                participant_limit="19",
            ),
        )

        self.assertEqual(response.status_code, 200)
        self.assertEqual(
            response.context["form"].errors["closing_date"],
            [PUBLISHED_CLOSING_DATE_EXTENSION_ERROR],
        )
        self.assertEqual(
            response.context["form"].errors["participant_limit"],
            [PUBLISHED_PARTICIPANT_LIMIT_INCREASE_ERROR],
        )
        self.experiment.refresh_from_db()
        self.assertEqual(
            self.experiment.closing_date,
            original_closing_date,
        )
        self.assertEqual(self.experiment.participant_limit, 20)
        self.assertFalse(AuditEvent.objects.exists())

    def test_limit_below_existing_participations_is_rejected(self):
        for _ in range(3):
            Participation.objects.create(experiment=self.experiment)
        self.client.force_login(self.owner)

        response = self.client.post(
            self.edit_url(),
            self.post_data(participant_limit="2"),
        )

        self.assertEqual(response.status_code, 200)
        self.assertEqual(
            response.context["form"].errors["participant_limit"],
            [PARTICIPANT_LIMIT_BELOW_COUNT_ERROR],
        )
        self.experiment.refresh_from_db()
        self.assertIsNone(self.experiment.participant_limit)
        self.assertFalse(AuditEvent.objects.exists())

    def test_final_states_reject_get_and_post_without_changes_or_audit(self):
        self.client.force_login(self.owner)

        for status in (
            ExperimentStatus.FINISHED,
            ExperimentStatus.CONSOLIDATED,
            ExperimentStatus.ARCHIVED,
        ):
            with self.subTest(status=status):
                Experiment.objects.filter(pk=self.experiment.pk).update(
                    status=status
                )
                get_response = self.client.get(self.edit_url())
                post_response = self.client.post(
                    self.edit_url(),
                    self.post_data(participant_limit="50"),
                )

                self.assertEqual(get_response.status_code, 403)
                self.assertEqual(post_response.status_code, 403)
                self.experiment.refresh_from_db()
                self.assertEqual(self.experiment.status, status)
                self.assertIsNone(self.experiment.participant_limit)

        self.assertFalse(AuditEvent.objects.exists())

    def test_foreign_active_experiment_is_not_disclosed(self):
        self.client.force_login(self.other_researcher)

        get_response = self.client.get(self.edit_url())
        post_response = self.client.post(
            self.edit_url(),
            self.post_data(participant_limit="20"),
        )

        self.assertEqual(get_response.status_code, 404)
        self.assertEqual(post_response.status_code, 404)
        self.assertFalse(AuditEvent.objects.exists())

    def test_dashboard_shows_edit_for_active_but_not_final_experiment(self):
        self.client.force_login(self.owner)

        active_response = self.client.get(reverse("experiments:list"))
        self.assertContains(
            active_response,
            f'href="{self.edit_url()}"',
            html=False,
        )

        Experiment.objects.filter(pk=self.experiment.pk).update(
            status=ExperimentStatus.FINISHED
        )
        finished_response = self.client.get(reverse("experiments:list"))
        self.assertNotContains(
            finished_response,
            f'href="{self.edit_url()}"',
            html=False,
        )


class VariableConfigurationServiceTests(TestCase):
    @classmethod
    def setUpTestData(cls):
        user_model = get_user_model()
        cls.owner = user_model.objects.create_user(
            email="variable-service-owner@example.com",
            password="a-secure-test-password",
            first_name="Variable",
            last_name="Owner",
        )
        cls.other_researcher = user_model.objects.create_user(
            email="variable-service-other@example.com",
            password="a-secure-test-password",
            first_name="Variable",
            last_name="Other",
        )

    def create_experiment(self, **overrides):
        values = {
            "researcher": self.owner,
            "name": "Variable service experiment",
            "description": "Variable configuration lifecycle.",
            "practice_attempts": 2,
            "official_attempts": 5,
            "min_wait_time_ms": 1000,
            "max_wait_time_ms": 3000,
        }
        values.update(overrides)
        return Experiment.objects.create(**values)

    def test_draft_services_create_update_and_delete_variables_and_options(self):
        experiment = self.create_experiment()

        variable = create_variable(
            experiment=experiment,
            actor=self.owner,
            name="Preferred side",
            description="Initial description",
            variable_type=VariableType.SINGLE_CHOICE,
            order=1,
        )
        option = create_variable_option(
            variable=variable,
            actor=self.owner,
            value="Left",
            order=1,
        )

        updated_variable = update_variable(
            variable=variable,
            actor=self.owner,
            name="Preferred stimulus side",
            description="Updated description",
            variable_type=VariableType.SINGLE_CHOICE,
            order=1,
        )
        updated_option = update_variable_option(
            option=option,
            actor=self.owner,
            value="Right",
            order=1,
        )

        self.assertEqual(updated_variable.name, "Preferred stimulus side")
        self.assertEqual(updated_option.value, "Right")

        delete_variable_option(option=updated_option, actor=self.owner)
        self.assertFalse(
            VariableOption.objects.filter(pk=option.pk).exists()
        )
        delete_variable(variable=updated_variable, actor=self.owner)
        self.assertFalse(Variable.objects.filter(pk=variable.pk).exists())

    def test_active_experiment_rejects_all_variable_and_option_mutations(self):
        experiment = self.create_experiment()
        variable = Variable.objects.create(
            experiment=experiment,
            name="Current choice",
            description="Must remain unchanged.",
            type=VariableType.SINGLE_CHOICE,
            order=1,
        )
        option = VariableOption.objects.create(
            variable=variable,
            value="Current option",
            order=1,
        )
        Experiment.objects.filter(pk=experiment.pk).update(
            status=ExperimentStatus.ACTIVE,
            activation_date=timezone.now(),
        )
        experiment.refresh_from_db()

        operations = {
            "create variable": lambda: create_variable(
                experiment=experiment,
                actor=self.owner,
                name="Blocked variable",
                description=None,
                variable_type=VariableType.NUMERIC,
                order=2,
            ),
            "update variable": lambda: update_variable(
                variable=variable,
                actor=self.owner,
                name="Blocked update",
                description="Changed",
                variable_type=VariableType.SINGLE_CHOICE,
                order=1,
            ),
            "delete variable": lambda: delete_variable(
                variable=variable,
                actor=self.owner,
            ),
            "create option": lambda: create_variable_option(
                variable=variable,
                actor=self.owner,
                value="Blocked option",
                order=2,
            ),
            "update option": lambda: update_variable_option(
                option=option,
                actor=self.owner,
                value="Blocked update",
                order=1,
            ),
            "delete option": lambda: delete_variable_option(
                option=option,
                actor=self.owner,
            ),
        }

        for operation_name, operation in operations.items():
            with self.subTest(operation=operation_name):
                with self.assertRaises(PermissionDenied):
                    operation()

        variable.refresh_from_db()
        option.refresh_from_db()
        self.assertEqual(variable.name, "Current choice")
        self.assertEqual(variable.order, 1)
        self.assertEqual(option.value, "Current option")
        self.assertEqual(option.order, 1)
        self.assertEqual(experiment.variables.count(), 1)
        self.assertEqual(variable.options.count(), 1)

    def test_all_non_draft_states_reject_variable_creation(self):
        for status in (
            ExperimentStatus.ACTIVE,
            ExperimentStatus.FINISHED,
            ExperimentStatus.CONSOLIDATED,
            ExperimentStatus.ARCHIVED,
        ):
            with self.subTest(status=status):
                experiment = self.create_experiment(
                    name=f"Variable state {status}",
                    status=status,
                )

                with self.assertRaises(PermissionDenied):
                    create_variable(
                        experiment=experiment,
                        actor=self.owner,
                        name="Blocked",
                        description=None,
                        variable_type=VariableType.NUMERIC,
                        order=1,
                    )

                self.assertFalse(experiment.variables.exists())

    def test_non_owner_cannot_configure_draft(self):
        experiment = self.create_experiment()

        with self.assertRaises(PermissionDenied):
            create_variable(
                experiment=experiment,
                actor=self.other_researcher,
                name="Unauthorized",
                description=None,
                variable_type=VariableType.BOOLEAN,
                order=1,
            )

        self.assertFalse(experiment.variables.exists())


class ExperimentPublishServiceTests(TestCase):
    @classmethod
    def setUpTestData(cls):
        user_model = get_user_model()
        cls.owner = user_model.objects.create_user(
            email="publish-service-owner@example.com",
            password="a-secure-test-password",
            first_name="Publish",
            last_name="Owner",
        )
        cls.other_researcher = user_model.objects.create_user(
            email="publish-service-other@example.com",
            password="a-secure-test-password",
            first_name="Publish",
            last_name="Other",
        )
        cls.admin = user_model.objects.create_superuser(
            email="publish-service-admin@example.com",
            password="a-secure-test-password",
            first_name="Publish",
            last_name="Admin",
        )

    def create_experiment(self, **overrides):
        values = {
            "researcher": self.owner,
            "name": "Publishable experiment",
            "description": "Complete configuration ready to publish.",
            "practice_attempts": 2,
            "official_attempts": 5,
            "min_wait_time_ms": 1000,
            "max_wait_time_ms": 3000,
        }
        values.update(overrides)
        return Experiment.objects.create(**values)

    def test_owner_publishes_draft_and_records_status_change(self):
        experiment = self.create_experiment()

        result = publish_experiment(
            experiment=experiment,
            actor=self.owner,
        )

        experiment.refresh_from_db()
        self.assertEqual(result.pk, experiment.pk)
        self.assertEqual(experiment.status, ExperimentStatus.ACTIVE)
        self.assertIsNotNone(experiment.activation_date)
        event = AuditEvent.objects.get()
        self.assertEqual(
            event.action,
            AuditAction.EXPERIMENT_STATUS_CHANGED,
        )
        self.assertEqual(event.actor, self.owner)
        self.assertEqual(event.experiment, experiment)
        self.assertEqual(
            event.metadata,
            {
                "previous_status": ExperimentStatus.DRAFT,
                "new_status": ExperimentStatus.ACTIVE,
                "transition": "PUBLISHED",
            },
        )

    def test_service_rejects_admin_and_non_owner_without_audit(self):
        experiment = self.create_experiment()

        for actor in (self.admin, self.other_researcher):
            with self.subTest(actor=actor.email):
                with self.assertRaises(PermissionDenied):
                    publish_experiment(
                        experiment=experiment,
                        actor=actor,
                    )

        experiment.refresh_from_db()
        self.assertEqual(experiment.status, ExperimentStatus.DRAFT)
        self.assertFalse(AuditEvent.objects.exists())

    def test_only_draft_can_be_published(self):
        for status in (
            ExperimentStatus.ACTIVE,
            ExperimentStatus.FINISHED,
            ExperimentStatus.CONSOLIDATED,
            ExperimentStatus.ARCHIVED,
        ):
            with self.subTest(status=status):
                experiment = self.create_experiment(
                    name=f"Already transitioned {status}",
                    status=status,
                    activation_date=timezone.now(),
                )

                with self.assertRaises(ValidationError):
                    publish_experiment(
                        experiment=experiment,
                        actor=self.owner,
                    )

                experiment.refresh_from_db()
                self.assertEqual(experiment.status, status)

        self.assertFalse(AuditEvent.objects.exists())

    def test_description_is_required_for_publication(self):
        experiment = self.create_experiment(description="")

        with self.assertRaises(ValidationError) as context:
            publish_experiment(
                experiment=experiment,
                actor=self.owner,
            )

        self.assertIn("description", context.exception.message_dict)
        experiment.refresh_from_db()
        self.assertEqual(experiment.status, ExperimentStatus.DRAFT)
        self.assertFalse(AuditEvent.objects.exists())

    def test_past_closing_date_cannot_be_published(self):
        experiment = self.create_experiment()
        Experiment.objects.filter(pk=experiment.pk).update(
            closing_date=timezone.now() - timedelta(days=1)
        )
        experiment.refresh_from_db()

        with self.assertRaises(ValidationError) as context:
            publish_experiment(
                experiment=experiment,
                actor=self.owner,
            )

        self.assertEqual(
            context.exception.message_dict["closing_date"],
            ["La fecha de cierre debe ser posterior al momento actual."],
        )
        experiment.refresh_from_db()
        self.assertEqual(experiment.status, ExperimentStatus.DRAFT)
        self.assertFalse(AuditEvent.objects.exists())

    def test_closing_date_expiring_during_publication_is_rejected(self):
        initial_time = timezone.now()
        experiment = self.create_experiment(
            closing_date=initial_time + timedelta(hours=1)
        )
        expired_time = initial_time + timedelta(hours=2)

        with patch(
            "django.utils.timezone.now",
            side_effect=[
                initial_time,
                expired_time,
                expired_time,
            ],
        ):
            with self.assertRaises(ValidationError):
                publish_experiment(
                    experiment=experiment,
                    actor=self.owner,
                )

        experiment.refresh_from_db()
        self.assertEqual(experiment.status, ExperimentStatus.DRAFT)
        self.assertIsNone(experiment.activation_date)
        self.assertFalse(AuditEvent.objects.exists())

    def test_single_choice_variable_requires_two_options(self):
        experiment = self.create_experiment()
        Variable.objects.create(
            experiment=experiment,
            name="Dominant hand",
            type=VariableType.SINGLE_CHOICE,
            order=1,
        )

        with self.assertRaises(ValidationError) as context:
            publish_experiment(
                experiment=experiment,
                actor=self.owner,
            )

        self.assertIn("variables", context.exception.message_dict)
        experiment.refresh_from_db()
        self.assertEqual(experiment.status, ExperimentStatus.DRAFT)

    def test_invalid_persisted_variable_configuration_blocks_publication(self):
        experiment = self.create_experiment()
        variable = Variable.objects.create(
            experiment=experiment,
            name="Boolean variable",
            type=VariableType.BOOLEAN,
            order=1,
        )
        VariableOption.objects.bulk_create(
            [
                VariableOption(
                    variable=variable,
                    value="Invalid option",
                    order=1,
                )
            ]
        )

        with self.assertRaises(ValidationError) as context:
            publish_experiment(
                experiment=experiment,
                actor=self.owner,
            )

        self.assertIn("variables", context.exception.message_dict)
        experiment.refresh_from_db()
        self.assertEqual(experiment.status, ExperimentStatus.DRAFT)
        self.assertFalse(AuditEvent.objects.exists())

    def test_variables_are_optional_and_configured_choice_is_accepted(self):
        experiment = self.create_experiment()
        variable = Variable.objects.create(
            experiment=experiment,
            name="Dominant hand",
            type=VariableType.SINGLE_CHOICE,
            order=1,
        )
        VariableOption.objects.create(
            variable=variable,
            value="Left",
            order=1,
        )
        VariableOption.objects.create(
            variable=variable,
            value="Right",
            order=2,
        )

        published = publish_experiment(
            experiment=experiment,
            actor=self.owner,
        )

        self.assertEqual(published.status, ExperimentStatus.ACTIVE)

    @patch(
        "experiments.services.record_audit_event",
        side_effect=RuntimeError("Audit persistence failed"),
    )
    def test_publication_is_atomic_when_audit_fails(self, mocked_audit):
        experiment = self.create_experiment()

        with self.assertRaises(RuntimeError):
            publish_experiment(
                experiment=experiment,
                actor=self.owner,
            )

        mocked_audit.assert_called_once()
        experiment.refresh_from_db()
        self.assertEqual(experiment.status, ExperimentStatus.DRAFT)
        self.assertIsNone(experiment.activation_date)


class ExperimentPublishViewTests(TestCase):
    @classmethod
    def setUpTestData(cls):
        user_model = get_user_model()
        cls.owner = user_model.objects.create_user(
            email="publish-view-owner@example.com",
            password="a-secure-test-password",
            first_name="Publish",
            last_name="Owner",
        )
        cls.other_researcher = user_model.objects.create_user(
            email="publish-view-other@example.com",
            password="a-secure-test-password",
            first_name="Publish",
            last_name="Other",
        )
        cls.admin = user_model.objects.create_superuser(
            email="publish-view-admin@example.com",
            password="a-secure-test-password",
            first_name="Publish",
            last_name="Admin",
        )

    def setUp(self):
        self.experiment = Experiment.objects.create(
            researcher=self.owner,
            name="Publish from dashboard",
            description="Complete experiment for publication view tests.",
            practice_attempts=2,
            official_attempts=5,
            min_wait_time_ms=1000,
            max_wait_time_ms=3000,
        )

    def publish_url(self):
        return reverse(
            "experiments:publish",
            args=[self.experiment.pk],
        )

    def test_anonymous_post_redirects_to_login(self):
        response = self.client.post(self.publish_url())

        self.assertRedirects(
            response,
            f"{reverse('accounts:login')}?next={self.publish_url()}",
        )
        self.experiment.refresh_from_db()
        self.assertEqual(self.experiment.status, ExperimentStatus.DRAFT)

    def test_admin_receives_403_and_cannot_publish(self):
        self.client.force_login(self.admin)

        response = self.client.post(self.publish_url())

        self.assertEqual(response.status_code, 403)
        self.experiment.refresh_from_db()
        self.assertEqual(self.experiment.status, ExperimentStatus.DRAFT)
        self.assertFalse(AuditEvent.objects.exists())

    def test_other_researcher_receives_404_without_audit(self):
        self.client.force_login(self.other_researcher)

        response = self.client.post(self.publish_url())

        self.assertEqual(response.status_code, 404)
        self.experiment.refresh_from_db()
        self.assertEqual(self.experiment.status, ExperimentStatus.DRAFT)
        self.assertFalse(AuditEvent.objects.exists())

    def test_get_is_not_allowed_and_does_not_publish(self):
        self.client.force_login(self.owner)

        response = self.client.get(self.publish_url())

        self.assertEqual(response.status_code, 405)
        self.experiment.refresh_from_db()
        self.assertEqual(self.experiment.status, ExperimentStatus.DRAFT)
        self.assertFalse(AuditEvent.objects.exists())

    def test_owner_post_publishes_redirects_and_shows_success_message(self):
        self.client.force_login(self.owner)

        response = self.client.post(self.publish_url(), follow=True)

        self.assertRedirects(response, reverse("experiments:list"))
        self.assertContains(
            response,
            "El experimento se publicó correctamente.",
        )
        self.experiment.refresh_from_db()
        self.assertEqual(self.experiment.status, ExperimentStatus.ACTIVE)
        self.assertEqual(AuditEvent.objects.count(), 1)

    def test_second_post_is_rejected_without_duplicate_audit(self):
        self.client.force_login(self.owner)
        self.client.post(self.publish_url())

        response = self.client.post(self.publish_url(), follow=True)

        self.assertRedirects(
            response,
            reverse("experiments:edit", args=[self.experiment.pk]),
        )
        self.assertContains(
            response,
            "El experimento ya fue publicado.",
        )
        self.assertEqual(AuditEvent.objects.count(), 1)

    def test_incomplete_configuration_stays_draft_without_audit(self):
        Experiment.objects.filter(pk=self.experiment.pk).update(
            description=""
        )
        self.client.force_login(self.owner)

        response = self.client.post(self.publish_url(), follow=True)

        self.assertRedirects(
            response,
            reverse("experiments:edit", args=[self.experiment.pk]),
        )
        self.assertContains(
            response,
            "El experimento necesita una descripción antes de publicarse.",
        )
        self.experiment.refresh_from_db()
        self.assertEqual(self.experiment.status, ExperimentStatus.DRAFT)
        self.assertFalse(AuditEvent.objects.exists())

    def test_dashboard_shows_post_publish_form_only_for_draft(self):
        self.client.force_login(self.owner)

        response = self.client.get(reverse("experiments:list"))

        self.assertContains(response, "Publicar")
        self.assertContains(
            response,
            f'action="{self.publish_url()}"',
            html=False,
        )
        self.assertContains(response, 'method="post"', html=False)
        self.assertContains(response, "csrfmiddlewaretoken")
        self.assertNotContains(response, "Enlace para participantes")

    def test_active_dashboard_hides_publish_and_links_public_flow(self):
        Experiment.objects.filter(pk=self.experiment.pk).update(
            status=ExperimentStatus.ACTIVE,
            activation_date=timezone.now(),
        )
        self.client.force_login(self.owner)

        response = self.client.get(reverse("experiments:list"))

        self.assertNotContains(response, "Publicar")
        self.assertNotContains(
            response,
            f'action="{self.publish_url()}"',
            html=False,
        )
        self.assertContains(
            response,
            reverse(
                "participations:public_experiment",
                args=[self.experiment.public_token],
            ),
        )
        self.assertContains(response, "Enlace para participantes")
        self.assertContains(
            response,
            "http://testserver"
            + reverse(
                "participations:public_experiment",
                args=[self.experiment.public_token],
            ),
        )


class ExperimentFinishServiceTests(TestCase):
    @classmethod
    def setUpTestData(cls):
        user_model = get_user_model()
        cls.owner = user_model.objects.create_user(
            email="finish-service-owner@example.com",
            password="a-secure-test-password",
            first_name="Finish",
            last_name="Owner",
        )
        cls.other_researcher = user_model.objects.create_user(
            email="finish-service-other@example.com",
            password="a-secure-test-password",
            first_name="Finish",
            last_name="Other",
        )
        cls.admin = user_model.objects.create_superuser(
            email="finish-service-admin@example.com",
            password="a-secure-test-password",
            first_name="Finish",
            last_name="Admin",
        )

    def create_experiment(self, **overrides):
        values = {
            "researcher": self.owner,
            "name": "Active experiment to finish",
            "description": "Manual finalization service test.",
            "status": ExperimentStatus.ACTIVE,
            "activation_date": timezone.now() - timedelta(days=1),
            "closing_date": timezone.now() + timedelta(days=2),
            "participant_limit": 20,
            "practice_attempts": 2,
            "official_attempts": 5,
            "min_wait_time_ms": 1000,
            "max_wait_time_ms": 3000,
        }
        values.update(overrides)
        return Experiment.objects.create(**values)

    def test_active_experiment_is_finished_without_changing_configuration(self):
        experiment = self.create_experiment()
        completion_date = timezone.now()
        original_values = {
            "name": experiment.name,
            "description": experiment.description,
            "activation_date": experiment.activation_date,
            "closing_date": experiment.closing_date,
            "participant_limit": experiment.participant_limit,
            "practice_attempts": experiment.practice_attempts,
            "official_attempts": experiment.official_attempts,
            "updated_at": experiment.updated_at,
        }

        with patch(
            "experiments.services.timezone.now",
            return_value=completion_date,
        ):
            result = finish_experiment(
                experiment=experiment,
                actor=self.owner,
            )

        experiment.refresh_from_db()
        self.assertEqual(result.pk, experiment.pk)
        self.assertEqual(experiment.status, ExperimentStatus.FINISHED)
        self.assertEqual(experiment.completion_date, completion_date)
        for field_name, original_value in original_values.items():
            with self.subTest(field=field_name):
                self.assertEqual(
                    getattr(experiment, field_name),
                    original_value,
                )

        event = AuditEvent.objects.get()
        self.assertEqual(
            event.action,
            AuditAction.EXPERIMENT_STATUS_CHANGED,
        )
        self.assertEqual(event.actor, self.owner)
        self.assertEqual(event.experiment, experiment)
        self.assertEqual(
            event.metadata,
            {
                "previous_status": ExperimentStatus.ACTIVE,
                "new_status": ExperimentStatus.FINISHED,
                "transition": "FINISHED",
            },
        )

    def test_non_active_states_cannot_be_finished(self):
        for status in (
            ExperimentStatus.DRAFT,
            ExperimentStatus.FINISHED,
            ExperimentStatus.CONSOLIDATED,
            ExperimentStatus.ARCHIVED,
        ):
            with self.subTest(status=status):
                experiment = self.create_experiment(
                    name=f"Cannot finish {status}",
                    status=status,
                )

                with self.assertRaises(ValidationError) as context:
                    finish_experiment(
                        experiment=experiment,
                        actor=self.owner,
                    )

                self.assertEqual(
                    context.exception.message_dict["status"],
                    ["El experimento ya no puede finalizarse."],
                )
                experiment.refresh_from_db()
                self.assertEqual(experiment.status, status)
                self.assertIsNone(experiment.completion_date)

        self.assertFalse(AuditEvent.objects.exists())

    def test_repeated_finalization_preserves_original_completion_date(self):
        experiment = self.create_experiment()
        original_completion_date = timezone.now()

        with patch(
            "experiments.services.timezone.now",
            return_value=original_completion_date,
        ):
            finish_experiment(experiment=experiment, actor=self.owner)

        with patch(
            "experiments.services.timezone.now",
            return_value=original_completion_date + timedelta(hours=1),
        ):
            with self.assertRaises(ValidationError):
                finish_experiment(experiment=experiment, actor=self.owner)

        experiment.refresh_from_db()
        self.assertEqual(experiment.status, ExperimentStatus.FINISHED)
        self.assertEqual(
            experiment.completion_date,
            original_completion_date,
        )
        self.assertEqual(AuditEvent.objects.count(), 1)

    def test_admin_and_non_owner_cannot_finish(self):
        experiment = self.create_experiment()

        for actor in (self.admin, self.other_researcher):
            with self.subTest(actor=actor.email):
                with self.assertRaises(PermissionDenied):
                    finish_experiment(
                        experiment=experiment,
                        actor=actor,
                    )

        experiment.refresh_from_db()
        self.assertEqual(experiment.status, ExperimentStatus.ACTIVE)
        self.assertIsNone(experiment.completion_date)
        self.assertFalse(AuditEvent.objects.exists())

    def test_service_rechecks_current_status_after_locking(self):
        experiment = self.create_experiment()
        Experiment.objects.filter(pk=experiment.pk).update(
            status=ExperimentStatus.FINISHED
        )

        with self.assertRaises(ValidationError):
            finish_experiment(
                experiment=experiment,
                actor=self.owner,
            )

        experiment.refresh_from_db()
        self.assertEqual(experiment.status, ExperimentStatus.FINISHED)
        self.assertIsNone(experiment.completion_date)
        self.assertFalse(AuditEvent.objects.exists())

    def test_expired_active_experiment_can_be_finished(self):
        experiment = self.create_experiment()
        historical_closing_date = timezone.now() - timedelta(seconds=1)
        Experiment.objects.filter(pk=experiment.pk).update(
            closing_date=historical_closing_date
        )
        experiment.refresh_from_db()

        finish_experiment(
            experiment=experiment,
            actor=self.owner,
        )

        experiment.refresh_from_db()
        self.assertEqual(experiment.status, ExperimentStatus.FINISHED)
        self.assertIsNotNone(experiment.completion_date)
        self.assertEqual(
            experiment.closing_date,
            historical_closing_date,
        )

    @patch(
        "experiments.services.record_audit_event",
        side_effect=RuntimeError("Audit persistence failed"),
    )
    def test_finalization_is_atomic_when_audit_fails(self, audit_mock):
        experiment = self.create_experiment()

        with self.assertRaises(RuntimeError):
            finish_experiment(
                experiment=experiment,
                actor=self.owner,
            )

        audit_mock.assert_called_once()
        experiment.refresh_from_db()
        self.assertEqual(experiment.status, ExperimentStatus.ACTIVE)
        self.assertIsNone(experiment.completion_date)


class ExperimentFinishViewTests(TestCase):
    @classmethod
    def setUpTestData(cls):
        user_model = get_user_model()
        cls.owner = user_model.objects.create_user(
            email="finish-view-owner@example.com",
            password="a-secure-test-password",
            first_name="Finish",
            last_name="View",
        )
        cls.other_researcher = user_model.objects.create_user(
            email="finish-view-other@example.com",
            password="a-secure-test-password",
            first_name="Other",
            last_name="Finish",
        )
        cls.admin = user_model.objects.create_superuser(
            email="finish-view-admin@example.com",
            password="a-secure-test-password",
            first_name="Admin",
            last_name="Finish",
        )

    def setUp(self):
        self.experiment = Experiment.objects.create(
            researcher=self.owner,
            name="Finish from dashboard",
            description="Active experiment for finish view tests.",
            status=ExperimentStatus.ACTIVE,
            activation_date=timezone.now() - timedelta(days=1),
            practice_attempts=2,
            official_attempts=5,
            min_wait_time_ms=1000,
            max_wait_time_ms=3000,
        )

    def finish_url(self):
        return reverse("experiments:finish", args=[self.experiment.pk])

    def public_url(self):
        return reverse(
            "participations:public_experiment",
            args=[self.experiment.public_token],
        )

    def test_anonymous_post_redirects_to_login(self):
        response = self.client.post(self.finish_url())

        self.assertRedirects(
            response,
            f"{reverse('accounts:login')}?next={self.finish_url()}",
        )
        self.experiment.refresh_from_db()
        self.assertEqual(self.experiment.status, ExperimentStatus.ACTIVE)

    def test_admin_receives_403(self):
        self.client.force_login(self.admin)

        response = self.client.post(self.finish_url())

        self.assertEqual(response.status_code, 403)
        self.experiment.refresh_from_db()
        self.assertEqual(self.experiment.status, ExperimentStatus.ACTIVE)
        self.assertFalse(AuditEvent.objects.exists())

    def test_other_researcher_receives_404(self):
        self.client.force_login(self.other_researcher)

        response = self.client.post(self.finish_url())

        self.assertEqual(response.status_code, 404)
        self.experiment.refresh_from_db()
        self.assertEqual(self.experiment.status, ExperimentStatus.ACTIVE)
        self.assertFalse(AuditEvent.objects.exists())

    def test_get_is_not_allowed(self):
        self.client.force_login(self.owner)

        response = self.client.get(self.finish_url())

        self.assertEqual(response.status_code, 405)
        self.experiment.refresh_from_db()
        self.assertEqual(self.experiment.status, ExperimentStatus.ACTIVE)
        self.assertFalse(AuditEvent.objects.exists())

    def test_owner_finishes_and_sees_success_message(self):
        self.client.force_login(self.owner)

        response = self.client.post(self.finish_url(), follow=True)

        self.assertRedirects(response, reverse("experiments:list"))
        self.assertContains(
            response,
            "El experimento fue finalizado correctamente.",
        )
        self.experiment.refresh_from_db()
        self.assertEqual(self.experiment.status, ExperimentStatus.FINISHED)
        self.assertEqual(AuditEvent.objects.count(), 1)

    def test_draft_and_finished_experiments_show_invalid_message(self):
        self.client.force_login(self.owner)

        for status in (
            ExperimentStatus.DRAFT,
            ExperimentStatus.FINISHED,
        ):
            with self.subTest(status=status):
                Experiment.objects.filter(pk=self.experiment.pk).update(
                    status=status
                )

                response = self.client.post(
                    self.finish_url(),
                    follow=True,
                )

                self.assertRedirects(response, reverse("experiments:list"))
                self.assertContains(
                    response,
                    "El experimento ya no puede finalizarse.",
                )
                self.experiment.refresh_from_db()
                self.assertEqual(self.experiment.status, status)

        self.assertFalse(AuditEvent.objects.exists())

    def test_dashboard_actions_follow_status(self):
        self.client.force_login(self.owner)

        active_response = self.client.get(reverse("experiments:list"))
        self.assertContains(active_response, "Finalizar")
        self.assertContains(
            active_response,
            f'action="{self.finish_url()}"',
            html=False,
        )
        self.assertContains(active_response, 'method="post"', html=False)
        self.assertContains(active_response, "Editar")
        self.assertNotContains(active_response, "Publicar")

        Experiment.objects.filter(pk=self.experiment.pk).update(
            status=ExperimentStatus.FINISHED
        )
        finished_response = self.client.get(reverse("experiments:list"))
        self.assertContains(finished_response, "Estado: Finalizado")
        self.assertContains(finished_response, "Resultados")
        self.assertNotContains(finished_response, "Editar")
        self.assertNotContains(finished_response, "Finalizar")
        self.assertNotContains(finished_response, "Publicar")
        self.assertNotContains(
            finished_response,
            f'action="{self.finish_url()}"',
            html=False,
        )

    def test_finishing_blocks_new_browsers_but_preserves_started_flow(self):
        browser_token = uuid.uuid4()
        participation = Participation.objects.create(
            experiment=self.experiment,
            browser_token=browser_token,
        )
        existing_participant = Client()
        session = existing_participant.session
        session[BROWSER_TOKEN_SESSION_KEY] = str(browser_token)
        session.save()
        self.client.force_login(self.owner)

        self.client.post(self.finish_url())

        new_participant_response = Client().get(self.public_url())
        existing_public_response = existing_participant.get(
            self.public_url()
        )
        existing_variables_response = existing_participant.get(
            reverse(
                "participations:variables",
                args=[participation.pk],
            )
        )

        self.assertEqual(new_participant_response.status_code, 403)
        self.assertContains(
            new_participant_response,
            "no está activo",
            status_code=403,
        )
        self.assertEqual(existing_public_response.status_code, 200)
        self.assertContains(
            existing_public_response,
            "Continuar experimento",
        )
        self.assertEqual(existing_variables_response.status_code, 200)
        self.assertEqual(
            Participation.objects.filter(
                experiment=self.experiment
            ).count(),
            1,
        )
