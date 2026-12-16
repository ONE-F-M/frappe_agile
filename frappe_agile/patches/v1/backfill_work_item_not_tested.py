# Copyright (c) 2026, One FM and contributors
# For license information, please see license.txt
"""Mark Work Items that have a PR link and no test verdict as Not tested."""

import frappe


def execute():
	frappe.db.set_value(
		"Work Item",
		{"pr_link": ["is", "set"], "test_verdict": ["is", "not set"]},
		"test_verdict",
		"Not tested",
		update_modified=False,
	)
