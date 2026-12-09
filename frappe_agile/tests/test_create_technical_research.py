# Copyright (c) 2026, One FM and contributors
# For license information, please see license.txt
"""Create Technical Research inserts only when the Work Item has no unsubmitted research."""

from unittest.mock import MagicMock, patch

import frappe
from frappe.tests.utils import FrappeTestCase

from frappe_agile.frappe_agile.custom.server_script.server_script import get_server_script_json_file
from frappe_agile.patches.v1.update_create_technical_research_script import execute

FILE = "create_technical_research.json"
SCRIPT_NAME = "Create Technical Research"


class TestCreateTechnicalResearch(FrappeTestCase):
	def _run(self, existing, description=""):
		doc = frappe._dict(
			name="WI-TEST", title="Topic", assignee_user="a@example.com", description=description
		)
		new_doc = MagicMock()
		script = get_server_script_json_file(FILE)["script"]
		with (
			patch.object(frappe.db, "exists", return_value=existing) as exists,
			patch.object(frappe, "new_doc", new_doc),
		):
			exec(script, {"frappe": frappe, "doc": doc})
		return exists, new_doc

	def test_an_unsubmitted_research_blocks_a_new_one(self):
		exists, new_doc = self._run("TR-1")
		exists.assert_called_once_with("Technical Research", {"source_work_item": "WI-TEST", "docstatus": 0})
		new_doc.assert_not_called()

	def test_no_unsubmitted_research_inserts_a_new_one(self):
		_, new_doc = self._run(None)
		new_doc.assert_called_once_with("Technical Research")
		new_doc.return_value.insert.assert_called_once()

	def test_the_new_doc_carries_title_assignee_source_and_summary(self):
		_, new_doc = self._run(None, description="<p>Some details</p>")
		technical_research = new_doc.return_value
		self.assertEqual(technical_research.title, "Topic")
		self.assertEqual(technical_research.assignee, "a@example.com")
		self.assertEqual(technical_research.source_work_item, "WI-TEST")
		self.assertEqual(technical_research.summary, "Some details")

	def test_the_patch_brings_the_site_record_to_the_json_script(self):
		frappe.db.set_value("Server Script", SCRIPT_NAME, "script", "pass")
		execute()
		self.assertEqual(
			frappe.db.get_value("Server Script", SCRIPT_NAME, "script"),
			get_server_script_json_file(FILE)["script"],
		)
