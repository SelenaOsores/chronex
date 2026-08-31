"""Tests for the read-only audit administration."""

from django.contrib import admin
from django.contrib.admin.sites import AdminSite
from django.contrib.auth import get_user_model
from django.test import RequestFactory, TestCase

from audit.admin import AuditEventAdmin
from audit.models import AuditAction, AuditEvent


class AuditEventAdminTests(TestCase):
    @classmethod
    def setUpTestData(cls):
        cls.admin_user = get_user_model().objects.create_superuser(
            email="audit-admin@example.com",
            password="a-secure-test-password",
            first_name="Radia",
            last_name="Perlman",
        )
        cls.event = AuditEvent.objects.create(
            action=AuditAction.EXPERIMENT_CREATED,
            actor=cls.admin_user,
            actor_identifier=cls.admin_user.email,
        )

    def setUp(self):
        self.model_admin = AuditEventAdmin(AuditEvent, AdminSite())
        self.request = RequestFactory().get("/admin/audit/auditevent/")
        self.request.user = self.admin_user

    def test_model_is_registered(self):
        self.assertIn(AuditEvent, admin.site._registry)

    def test_does_not_allow_add_or_delete(self):
        self.assertFalse(self.model_admin.has_add_permission(self.request))
        self.assertFalse(
            self.model_admin.has_delete_permission(self.request, self.event)
        )

    def test_all_model_fields_are_read_only(self):
        field_names = {field.name for field in AuditEvent._meta.fields}

        self.assertEqual(
            set(self.model_admin.readonly_fields),
            field_names,
        )

    def test_allows_detail_view_without_editable_fields(self):
        self.assertFalse(
            self.model_admin.has_change_permission(self.request, self.event)
        )
        self.assertFalse(
            self.model_admin.has_change_permission(self.request, None)
        )
        self.assertEqual(
            self.model_admin.get_readonly_fields(self.request, self.event),
            self.model_admin.readonly_fields,
        )
