# Copyright (c) 2026, One FM and contributors
# For license information, please see license.txt

import frappe
from frappe.tests.utils import FrappeTestCase

from frappe_agile.patches.v1.set_test_gate_mode_to_observe import execute

SETTINGS = "Frappe Agile Settings"


class TestSetTestGateModeToObserve(FrappeTestCase):
	def setUp(self):
		previous = frappe.db.get_single_value(SETTINGS, "test_gate_mode")
		self.addCleanup(frappe.db.set_single_value, SETTINGS, "test_gate_mode", previous or "Observe")

	def test_a_site_with_no_mode_gets_observe(self):
		frappe.db.set_single_value(SETTINGS, "test_gate_mode", "")
		execute()
		self.assertEqual(frappe.db.get_single_value(SETTINGS, "test_gate_mode"), "Observe")

	def test_a_mode_that_was_chosen_is_kept(self):
		for mode in ("Off", "Enforce"):
			frappe.db.set_single_value(SETTINGS, "test_gate_mode", mode)
			execute()
			self.assertEqual(frappe.db.get_single_value(SETTINGS, "test_gate_mode"), mode)
