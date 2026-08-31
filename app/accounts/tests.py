import re

from django.contrib import admin
from django.contrib.auth import SESSION_KEY, authenticate, get_user_model
from django.contrib.auth.models import Group
from django.contrib.auth.tokens import default_token_generator
from django.core import mail
from django.core.exceptions import ValidationError
from django.test import TestCase, override_settings
from django.urls import reverse
from django.utils.encoding import force_bytes
from django.utils.http import urlsafe_base64_encode

from accounts.forms import (
    AccountAdminChangeForm,
    AccountAdminCreationForm,
)
from accounts.models import User
from core.choices import UserRole


class UserManagerTests(TestCase):
    def test_create_user_uses_email_as_login(self):
        user = get_user_model().objects.create_user(
            email="Researcher@Example.com",
            password="a-secure-test-password",
            first_name="Ada",
            last_name="Lovelace",
        )

        self.assertEqual(user.email, "researcher@example.com")
        self.assertEqual(user.role, UserRole.RESEARCHER)
        self.assertTrue(user.check_password("a-secure-test-password"))
        self.assertEqual(
            authenticate(email=user.email, password="a-secure-test-password"),
            user,
        )

    def test_create_superuser_has_admin_access(self):
        user = get_user_model().objects.create_superuser(
            email="admin@example.com",
            password="a-secure-test-password",
            first_name="Admin",
            last_name="Chronex",
        )

        self.assertEqual(user.role, UserRole.ADMIN)
        self.assertTrue(user.is_staff)
        self.assertTrue(user.is_superuser)

    def test_email_is_required(self):
        with self.assertRaisesMessage(ValueError, "The email address is required."):
            get_user_model().objects.create_user(
                email="",
                password="a-secure-test-password",
                first_name="No",
                last_name="Email",
            )


class AuthenticationViewTests(TestCase):
    @classmethod
    def setUpTestData(cls):
        cls.password = "a-secure-test-password"
        cls.user = get_user_model().objects.create_user(
            email="web-researcher@example.com",
            password=cls.password,
            first_name="Katherine",
            last_name="Johnson",
        )
        cls.admin = get_user_model().objects.create_superuser(
            email="web-admin@example.com",
            password=cls.password,
            first_name="Web",
            last_name="Admin",
        )

    def test_login_renders_expected_template_and_reset_link(self):
        response = self.client.get(reverse("accounts:login"))

        self.assertEqual(response.status_code, 200)
        self.assertTemplateUsed(response, "accounts/login.html")
        self.assertContains(response, "Iniciar sesión")
        self.assertContains(response, reverse("accounts:password_reset"))

    def test_researcher_login_redirects_to_experiment_list(self):
        response = self.client.post(
            reverse("accounts:login"),
            {
                "username": self.user.email,
                "password": self.password,
            },
        )

        self.assertRedirects(response, reverse("experiments:list"))
        self.assertEqual(
            int(self.client.session[SESSION_KEY]),
            self.user.pk,
        )

    def test_admin_login_redirects_to_functional_administration(self):
        response = self.client.post(
            reverse("accounts:login"),
            {
                "username": self.admin.email,
                "password": self.password,
            },
        )

        self.assertRedirects(response, reverse("administration:dashboard"))
        self.assertEqual(
            int(self.client.session[SESSION_KEY]),
            self.admin.pk,
        )

    def test_logout_rejects_get_and_accepts_post(self):
        self.client.force_login(self.user)
        logout_url = reverse("accounts:logout")

        get_response = self.client.get(logout_url)

        self.assertEqual(get_response.status_code, 405)
        self.assertIn(SESSION_KEY, self.client.session)

        post_response = self.client.post(logout_url)

        self.assertRedirects(post_response, reverse("core:home"))
        self.assertNotIn(SESSION_KEY, self.client.session)


@override_settings(
    EMAIL_BACKEND="django.core.mail.backends.locmem.EmailBackend",
)
class PasswordResetViewTests(TestCase):
    @classmethod
    def setUpTestData(cls):
        cls.user = get_user_model().objects.create_user(
            email="password-reset@example.com",
            password="old-secure-test-password",
            first_name="Dorothy",
            last_name="Vaughan",
        )

    def test_password_reset_form_is_accessible(self):
        response = self.client.get(reverse("accounts:password_reset"))

        self.assertEqual(response.status_code, 200)
        self.assertTemplateUsed(response, "accounts/password_reset_form.html")
        self.assertContains(response, "Recuperar contraseña")
        self.assertContains(
            response,
            "Ingresá el correo electrónico asociado a tu cuenta.",
        )
        self.assertContains(response, "Correo electrónico")

    def test_valid_request_redirects_and_generates_templated_email(self):
        response = self.client.post(
            reverse("accounts:password_reset"),
            {"email": self.user.email},
        )

        self.assertRedirects(
            response,
            reverse("accounts:password_reset_done"),
        )
        self.assertEqual(len(mail.outbox), 1)
        message = mail.outbox[0]
        self.assertEqual(
            message.subject,
            "Recuperación de contraseña de Chronex",
        )
        self.assertIn(
            "Solicitaste restablecer la contraseña de tu cuenta de Chronex.",
            message.body,
        )
        self.assertRegex(
            message.body,
            r"/accounts/reset/[^/]+/[^/]+/",
        )
        self.assertNotIn("old-secure-test-password", message.body)

    def test_password_reset_done_uses_expected_template(self):
        response = self.client.get(reverse("accounts:password_reset_done"))

        self.assertEqual(response.status_code, 200)
        self.assertTemplateUsed(response, "accounts/password_reset_done.html")

    def test_email_link_allows_password_change_and_completion(self):
        self.client.post(
            reverse("accounts:password_reset"),
            {"email": self.user.email},
        )
        match = re.search(
            r"http://testserver(?P<path>/accounts/reset/[^/]+/[^/]+/)",
            mail.outbox[0].body,
        )

        self.assertIsNotNone(match)

        reset_path = match.group("path")

        confirm_response = self.client.get(reset_path, follow=True)

        self.assertEqual(confirm_response.status_code, 200)
        self.assertTemplateUsed(
            confirm_response,
            "accounts/password_reset_confirm.html",
        )
        confirm_path = confirm_response.request["PATH_INFO"]
        new_password = "new-secure-test-password"
        complete_response = self.client.post(
            confirm_path,
            {
                "new_password1": new_password,
                "new_password2": new_password,
            },
            follow=True,
        )

        self.assertEqual(complete_response.status_code, 200)
        self.assertTemplateUsed(
            complete_response,
            "accounts/password_reset_complete.html",
        )
        self.user.refresh_from_db()
        self.assertTrue(self.user.check_password(new_password))

    def test_unknown_email_does_not_reveal_account(self):
        response = self.client.post(
            reverse("accounts:password_reset"),
            {"email": "unknown@example.com"},
            follow=True,
        )

        self.assertEqual(response.status_code, 200)
        self.assertContains(
            response,
            "Si existe una cuenta asociada a esa dirección",
        )
        self.assertEqual(len(mail.outbox), 0)

    def test_inactive_user_does_not_receive_email_or_get_activated(self):
        self.user.is_active = False
        self.user.save()

        response = self.client.post(
            reverse("accounts:password_reset"),
            {"email": self.user.email},
            follow=True,
        )

        self.assertEqual(response.status_code, 200)
        self.assertContains(
            response,
            "Si existe una cuenta asociada a esa dirección",
        )
        self.assertEqual(len(mail.outbox), 0)
        self.user.refresh_from_db()
        self.assertFalse(self.user.is_active)

    def test_reset_replaces_password_once_and_preserves_account_access(self):
        original_role = self.user.role
        original_is_active = self.user.is_active
        original_is_staff = self.user.is_staff
        original_is_superuser = self.user.is_superuser
        old_password = "old-secure-test-password"
        new_password = "Chronex-Reset-2026!Safe"

        self.client.post(
            reverse("accounts:password_reset"),
            {"email": self.user.email},
        )
        original_link = re.search(
            r"http://testserver(?P<path>/accounts/reset/[^/]+/[^/]+/)",
            mail.outbox[0].body,
        ).group("path")
        confirm_response = self.client.get(original_link, follow=True)
        confirm_path = confirm_response.request["PATH_INFO"]

        complete_response = self.client.post(
            confirm_path,
            {
                "new_password1": new_password,
                "new_password2": new_password,
            },
            follow=True,
        )

        self.assertTemplateUsed(
            complete_response,
            "accounts/password_reset_complete.html",
        )
        self.assertContains(complete_response, "Contraseña actualizada")
        self.assertIsNone(
            authenticate(email=self.user.email, password=old_password)
        )
        self.assertEqual(
            authenticate(email=self.user.email, password=new_password),
            self.user,
        )
        reused_response = self.client.get(original_link, follow=True)
        self.assertContains(reused_response, "Enlace no válido")

        self.user.refresh_from_db()
        self.assertEqual(self.user.role, original_role)
        self.assertEqual(self.user.is_active, original_is_active)
        self.assertEqual(self.user.is_staff, original_is_staff)
        self.assertEqual(self.user.is_superuser, original_is_superuser)

    def test_invalid_token_is_rejected(self):
        uid = urlsafe_base64_encode(force_bytes(self.user.pk))
        response = self.client.get(
            reverse(
                "accounts:password_reset_confirm",
                kwargs={"uidb64": uid, "token": "invalid-token"},
            )
        )

        self.assertEqual(response.status_code, 200)
        self.assertContains(response, "Enlace no válido")

    def test_token_generated_for_another_user_is_rejected(self):
        other_user = get_user_model().objects.create_user(
            email="another-reset-user@example.com",
            password="other-secure-test-password",
            first_name="Other",
            last_name="User",
        )
        other_uid = urlsafe_base64_encode(force_bytes(other_user.pk))
        token = default_token_generator.make_token(self.user)

        response = self.client.get(
            reverse(
                "accounts:password_reset_confirm",
                kwargs={"uidb64": other_uid, "token": token},
            )
        )

        self.assertEqual(response.status_code, 200)
        self.assertContains(response, "Enlace no válido")


class HomeViewTests(TestCase):
    @classmethod
    def setUpTestData(cls):
        cls.user = get_user_model().objects.create_user(
            email="home-researcher@example.com",
            password="a-secure-test-password",
            first_name="Margaret",
            last_name="Hamilton",
        )
        cls.admin = get_user_model().objects.create_superuser(
            email="home-admin@example.com",
            password="a-secure-test-password",
            first_name="Home",
            last_name="Admin",
        )

    def test_anonymous_home_shows_login_without_admin_link(self):
        response = self.client.get(reverse("core:home"))

        self.assertEqual(response.status_code, 200)
        self.assertTemplateUsed(response, "core/home.html")
        self.assertContains(response, "Chronex")
        self.assertContains(response, reverse("accounts:login"))
        self.assertNotContains(
            response,
            reverse("admin:index"),
        )
        self.assertNotContains(response, "Cerrar sesión")

    def test_authenticated_home_shows_greeting_and_post_logout(self):
        self.client.force_login(self.user)
        response = self.client.get(reverse("core:home"))

        self.assertContains(response, "Bienvenido")
        self.assertContains(response, self.user.get_full_name())
        self.assertContains(response, "Mis experimentos")
        self.assertContains(response, "Cerrar sesión")
        self.assertContains(
            response,
            f'action="{reverse("accounts:logout")}"',
            html=False,
        )
        self.assertNotContains(response, 'href="/accounts/logout/"')

    def test_admin_home_hides_researcher_actions_and_shows_admin(self):
        self.client.force_login(self.admin)

        response = self.client.get(reverse("core:home"))

        self.assertNotContains(response, "Mis experimentos")
        self.assertNotContains(response, "Crear experimento")
        self.assertContains(response, "Panel administrativo")
        self.assertContains(response, reverse("administration:dashboard"))
        self.assertNotContains(response, reverse("admin:index"))


class AccountAdminFormTests(TestCase):
    password = "a-secure-test-password"

    @staticmethod
    def creation_data(**overrides):
        data = {
            "email": "new-account@example.com",
            "first_name": "New",
            "last_name": "Account",
            "role": UserRole.RESEARCHER,
            "is_active": True,
            "password1": AccountAdminFormTests.password,
            "password2": AccountAdminFormTests.password,
        }
        data.update(overrides)
        return data

    def test_creation_form_excludes_individual_permissions(self):
        form = AccountAdminCreationForm()

        self.assertNotIn("groups", form.fields)
        self.assertNotIn("user_permissions", form.fields)
        self.assertNotIn("is_superuser", form.fields)

    def test_change_form_excludes_individual_permissions(self):
        form = AccountAdminChangeForm()

        self.assertNotIn("groups", form.fields)
        self.assertNotIn("user_permissions", form.fields)

    def test_creation_form_creates_researcher_without_admin_privileges(self):
        form = AccountAdminCreationForm(data=self.creation_data())

        self.assertTrue(form.is_valid(), form.errors)
        user = form.save()

        self.assertEqual(user.role, UserRole.RESEARCHER)
        self.assertFalse(user.is_staff)
        self.assertFalse(user.is_superuser)

    def test_creation_form_creates_operational_admin_as_staff(self):
        form = AccountAdminCreationForm(
            data=self.creation_data(
                email="operational-admin@example.com",
                role=UserRole.ADMIN,
            )
        )

        self.assertTrue(form.is_valid(), form.errors)
        user = form.save()

        self.assertEqual(user.role, UserRole.ADMIN)
        self.assertTrue(user.is_staff)
        self.assertFalse(user.is_superuser)

    def test_researcher_superuser_combination_fails_model_validation(self):
        user = User(
            email="invalid-role@example.com",
            first_name="Invalid",
            last_name="Role",
            role=UserRole.RESEARCHER,
            is_superuser=True,
        )
        user.set_password(self.password)

        with self.assertRaises(ValidationError):
            user.save()

        self.assertFalse(
            User.objects.filter(email=user.email).exists()
        )

    def test_manager_rejects_is_staff_inconsistent_with_role(self):
        with self.assertRaisesMessage(
            ValueError,
            "is_staff must match the selected role.",
        ):
            User.objects.create_user(
                email="invalid-staff@example.com",
                password=self.password,
                first_name="Invalid",
                last_name="Staff",
                role=UserRole.RESEARCHER,
                is_staff=True,
            )

    def test_superuser_manager_requires_all_technical_flags(self):
        with self.assertRaisesMessage(
            ValueError,
            "A superuser must have is_staff=True.",
        ):
            User.objects.create_superuser(
                email="invalid-superuser@example.com",
                password=self.password,
                first_name="Invalid",
                last_name="Superuser",
                is_staff=False,
            )


class RoleBasedUserAdminTests(TestCase):
    """The technical Django Admin exposes accounts in read-only mode."""

    password = "a-secure-test-password"

    @classmethod
    def setUpTestData(cls):
        cls.superuser = User.objects.create_superuser(
            email="technical-superuser@example.com",
            password=cls.password,
            first_name="Technical",
            last_name="Superuser",
        )
        cls.operational_admin = User.objects.create_user(
            email="operational-admin@example.com",
            password=cls.password,
            first_name="Operational",
            last_name="Admin",
            role=UserRole.ADMIN,
        )
        cls.researcher = User.objects.create_user(
            email="existing-researcher@example.com",
            password=cls.password,
            first_name="Existing",
            last_name="Researcher",
        )

    def test_admin_configuration_hides_permission_assignments(self):
        user_admin = admin.site._registry[User]

        self.assertNotIn("groups", user_admin.fieldsets)
        flattened_fields = {
            field
            for _, options in user_admin.fieldsets
            for field in options["fields"]
        }
        for hidden_field in ("groups", "user_permissions"):
            self.assertNotIn(hidden_field, flattened_fields)

    def test_group_is_not_registered_in_admin(self):
        self.assertNotIn(Group, admin.site._registry)

    def test_add_is_forbidden_and_detail_is_read_only(self):
        self.client.force_login(self.superuser)

        add_response = self.client.get(reverse("admin:accounts_user_add"))
        change_response = self.client.get(
            reverse(
                "admin:accounts_user_change",
                args=[self.researcher.pk],
            )
        )

        self.assertEqual(add_response.status_code, 403)
        self.assertEqual(change_response.status_code, 200)
        fields = change_response.context["adminform"].form.fields
        self.assertNotIn("groups", fields)
        self.assertNotIn("user_permissions", fields)
        self.assertFalse(change_response.context["has_change_permission"])
        self.assertNotContains(change_response, 'name="_save"')

    def test_changelist_exposes_role_status_search_and_filters(self):
        self.client.force_login(self.superuser)
        user_admin = admin.site._registry[User]

        self.assertEqual(
            user_admin.list_display,
            (
                "email",
                "full_name",
                "role",
                "is_active",
                "is_superuser",
                "date_joined",
            ),
        )
        self.assertIn("role", user_admin.list_filter)
        self.assertIn("is_active", user_admin.list_filter)
        self.assertIn("is_superuser", user_admin.list_filter)
        self.assertEqual(
            user_admin.search_fields,
            ("email", "first_name", "last_name"),
        )

        search_response = self.client.get(
            reverse("admin:accounts_user_changelist"),
            {"q": "Existing Researcher"},
        )
        role_response = self.client.get(
            reverse("admin:accounts_user_changelist"),
            {"role": UserRole.RESEARCHER},
        )

        self.assertContains(search_response, self.researcher.email)
        self.assertContains(role_response, self.researcher.email)
        self.assertNotContains(
            role_response,
            self.operational_admin.email,
        )

    def test_researcher_cannot_access_django_admin(self):
        self.client.force_login(self.researcher)

        response = self.client.get(reverse("admin:index"))

        self.assertEqual(response.status_code, 302)
        self.assertIn(reverse("admin:login"), response.url)

    def test_operational_admin_can_access_django_admin(self):
        self.client.force_login(self.operational_admin)

        response = self.client.get(reverse("admin:index"))

        self.assertEqual(response.status_code, 200)

    def test_operational_admin_cannot_create_accounts(self):
        self.client.force_login(self.operational_admin)

        response = self.client.post(
            reverse("admin:accounts_user_add"),
            {"email": "created-from-admin@example.com"},
        )

        self.assertEqual(response.status_code, 403)
        self.assertFalse(
            User.objects.filter(email="created-from-admin@example.com").exists()
        )

    def test_operational_admin_cannot_modify_itself(self):
        self.client.force_login(self.operational_admin)
        change_url = reverse(
            "admin:accounts_user_change",
            args=[self.operational_admin.pk],
        )

        response = self.client.post(
            change_url,
            {"role": UserRole.ADMIN, "is_superuser": "on"},
        )

        self.assertEqual(response.status_code, 403)
        self.operational_admin.refresh_from_db()
        self.assertFalse(self.operational_admin.is_superuser)

    def test_operational_admin_cannot_modify_or_demote_superuser(self):
        self.client.force_login(self.operational_admin)
        change_url = reverse(
            "admin:accounts_user_change",
            args=[self.superuser.pk],
        )

        get_response = self.client.get(change_url)
        post_response = self.client.post(
            change_url,
            {"role": UserRole.RESEARCHER},
        )

        self.assertEqual(get_response.status_code, 200)
        self.assertFalse(get_response.context["has_change_permission"])
        self.assertEqual(post_response.status_code, 403)
        self.superuser.refresh_from_db()
        self.assertTrue(self.superuser.is_superuser)

    def test_superuser_cannot_change_researcher_role_through_admin(self):
        self.client.force_login(self.superuser)
        change_url = reverse(
            "admin:accounts_user_change",
            args=[self.researcher.pk],
        )

        response = self.client.post(
            change_url,
            {"role": UserRole.ADMIN},
        )
        self.assertEqual(response.status_code, 403)
        self.researcher.refresh_from_db()
        self.assertEqual(self.researcher.role, UserRole.RESEARCHER)
        self.assertFalse(self.researcher.is_staff)
        self.assertFalse(self.researcher.is_superuser)
