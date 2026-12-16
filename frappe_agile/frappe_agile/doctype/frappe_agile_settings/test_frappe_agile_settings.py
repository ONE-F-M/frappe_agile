# Copyright (c) 2026, One FM and Contributors
# See license.txt

import frappe
from frappe.tests.utils import FrappeTestCase

SETTINGS = "Frappe Agile Settings"
TEST_USERS = {
	"Process Owner": "test-gate-owner@example.com",
	"Developer": "test-gate-developer@example.com",
}


class TestFrappeAgileSettings(FrappeTestCase):
	@classmethod
	def setUpClass(cls):
		super().setUpClass()
		for role, email in TEST_USERS.items():
			cls._user_with_role(role, email)

	@classmethod
	def tearDownClass(cls):
		frappe.set_user("Administrator")
		for email in TEST_USERS.values():
			frappe.delete_doc("User", email, force=True, ignore_permissions=True)
		super().tearDownClass()

	@staticmethod
	def _user_with_role(role, email):
		if not frappe.db.exists("Role", role):
			frappe.get_doc({"doctype": "Role", "role_name": role}).insert(ignore_permissions=True)
		if not frappe.db.exists("User", email):
			user = frappe.get_doc(
				{
					"doctype": "User",
					"email": email,
					"first_name": "Gate",
					"send_welcome_email": 0,
					"roles": [{"role": role}],
				}
			)
			user.insert(ignore_permissions=True)

	def _as(self, role):
		frappe.set_user(TEST_USERS[role])
		self.addCleanup(frappe.set_user, "Administrator")

	def test_the_test_gate_mode_offers_off_observe_and_enforce_and_defaults_to_observe(self):
		field = frappe.get_meta(SETTINGS).get_field("test_gate_mode")
		self.assertEqual(field.fieldtype, "Select")
		self.assertEqual(field.options.split("\n"), ["Off", "Observe", "Enforce"])
		self.assertEqual(field.default, "Observe")

	def test_only_the_gate_field_is_open_to_a_process_owner(self):
		meta = frappe.get_meta(SETTINGS)
		fields = {df.fieldname: df.permlevel for df in meta.fields}
		self.assertEqual(fields.pop("test_gate_mode"), 0)
		self.assertEqual(fields.pop("test_gate_section"), 0)
		self.assertTrue(fields)
		self.assertEqual(set(fields.values()), {1})

	def test_a_process_owner_can_change_the_test_gate_mode(self):
		previous = frappe.db.get_single_value(SETTINGS, "test_gate_mode")
		self.addCleanup(frappe.db.set_single_value, SETTINGS, "test_gate_mode", previous or "Observe")
		self._as("Process Owner")
		settings = frappe.get_doc(SETTINGS)
		settings.test_gate_mode = "Enforce"
		settings.save()
		self.assertEqual(frappe.db.get_single_value(SETTINGS, "test_gate_mode"), "Enforce")

	def test_a_process_owner_cannot_change_the_other_settings(self):
		previous = frappe.db.get_single_value(SETTINGS, "backlog_status")
		self.addCleanup(frappe.db.set_single_value, SETTINGS, "backlog_status", previous)
		self._as("Process Owner")
		settings = frappe.get_doc(SETTINGS)
		settings.backlog_status = "Done"
		settings.save()
		self.assertEqual(frappe.db.get_single_value(SETTINGS, "backlog_status"), previous)

	def test_a_user_who_may_not_edit_the_settings_is_refused(self):
		self._as("Developer")
		self.assertFalse(frappe.has_permission(SETTINGS, "write"))
		settings = frappe.get_doc(SETTINGS)
		settings.test_gate_mode = "Enforce"
		with self.assertRaises(frappe.PermissionError):
			settings.save()
