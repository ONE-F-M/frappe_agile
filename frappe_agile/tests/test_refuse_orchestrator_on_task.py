# Copyright (c) 2026, One FM and contributors
# For license information, please see license.txt
"""A Task cannot be saved with the Orchestrator box ticked; a User Story or Bug can."""

import frappe
from frappe.tests.utils import FrappeTestCase

from frappe_agile.frappe_agile.custom.server_script.server_script import get_server_script_json_file

FILE = "refuse_orchestrator_on_task.json"


class TestRefuseOrchestratorOnTask(FrappeTestCase):
	def _run(self, work_item_type, orchestrator):
		doc = frappe.get_doc(
			{
				"doctype": "Work Item",
				"title": "_Test refuse orchestrator",
				"work_item_type": work_item_type,
				"orchestrator": orchestrator,
			}
		)
		script = get_server_script_json_file(FILE)["script"]
		exec(script, {"frappe": frappe, "_": frappe._, "doc": doc})

	def test_a_task_with_the_orchestrator_ticked_is_refused(self):
		with self.assertRaises(frappe.ValidationError):
			self._run("Task", 1)

	def test_a_task_without_the_orchestrator_is_allowed(self):
		self._run("Task", 0)

	def test_a_bug_with_the_orchestrator_ticked_is_allowed(self):
		self._run("Bug", 1)

	def test_a_user_story_with_the_orchestrator_ticked_is_allowed(self):
		self._run("User Story", 1)

	def test_the_script_runs_before_every_save_on_work_item(self):
		definition = get_server_script_json_file(FILE)
		self.assertEqual(definition["reference_doctype"], "Work Item")
		self.assertEqual(definition["doctype_event"], "Before Save")
		self.assertEqual(definition["disabled"], 0)
