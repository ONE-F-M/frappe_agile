# Copyright (c) 2026, One FM and contributors
# For license information, please see license.txt
"""Set the test gate to Observe on sites that have not chosen a mode."""

import frappe


def execute():
	if not frappe.db.get_single_value("Frappe Agile Settings", "test_gate_mode"):
		frappe.db.set_single_value("Frappe Agile Settings", "test_gate_mode", "Observe")
