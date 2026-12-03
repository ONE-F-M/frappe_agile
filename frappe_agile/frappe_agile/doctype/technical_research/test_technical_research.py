# Copyright (c) 2026, One FM and Contributors
# See license.txt

import frappe
from frappe.tests.utils import FrappeTestCase
from frappe.utils import add_days, today

PROJECT_NAME = "_Test Technical Research Project"
SOURCE_TITLE = "Test Research Source"
SETTING = "research_work_item_reporter"
REPORTER_MESSAGE = (
	"Set Research Work Item Reporter in Frappe Agile Settings before approving "
	"research that creates Work Items."
)
ROWS = [
	{"work_item_type": "Task", "title": "Research WI 1", "description": "First item"},
	{"work_item_type": "User Story", "title": "Research WI 2", "description": "Second item"},
]


def make_project():
	name = PROJECT_NAME
	existing = frappe.db.get_value("Project", {"project_name": name}, "name")
	if existing:
		return existing
	return (
		frappe.get_doc({"doctype": "Project", "project_name": name, "custom_sprint_prefix": "TRSRCH"})
		.insert(ignore_permissions=True)
		.name
	)


def make_sprint(project, start_date):
	return frappe.get_doc(
		{
			"doctype": "Sprint",
			"project": project,
			"status": "Draft",
			"start_date": start_date,
			"end_date": add_days(start_date, 6),
			"sprint_goal": "Test Sprint Goal",
		}
	).insert(ignore_permissions=True)


def make_technical_research(**kwargs):
	values = {
		"doctype": "Technical Research",
		"title": "Test Research",
		"assignee": "Administrator",
		"create_work_items": "Yes",
		"work_item": ROWS,
	}
	values.update(kwargs)
	return frappe.get_doc(values)


class TestTechnicalResearch(FrappeTestCase):
	def setUp(self):
		self._cleanup()
		project = make_project()
		self.source_sprint = make_sprint(project, add_days(today(), -7))
		self.next_sprint = make_sprint(project, today())
		self.source_work_item = frappe.get_doc(
			{
				"doctype": "Work Item",
				"work_item_type": "User Story",
				"title": "Test Research Source",
				"sprint": self.source_sprint.name,
				"workflow_state": "Open",
				"status": "Open",
			}
		).insert(ignore_permissions=True)
		self.reporter = "test_research_reporter@example.com"
		if not frappe.db.exists("User", self.reporter):
			frappe.get_doc(
				{
					"doctype": "User",
					"email": self.reporter,
					"first_name": "Research Reporter",
					"send_welcome_email": 0,
				}
			).insert(ignore_permissions=True)
		frappe.db.set_single_value("Frappe Agile Settings", SETTING, self.reporter)

	def tearDown(self):
		frappe.db.rollback()
		self._cleanup()

	def _cleanup(self):
		sprints = frappe.get_all("Sprint", filters={"project": PROJECT_NAME}, pluck="name")
		research = frappe.get_all("Technical Research", filters={"title": "Test Research"}, pluck="name")
		titles = [row["title"] for row in ROWS] + [SOURCE_TITLE]
		if research:
			frappe.db.delete("Technical Research Work Item", {"parent": ["in", research]})
			frappe.db.delete("Technical Research", {"name": ["in", research]})
		if sprints:
			frappe.db.delete("Sprint Work Item", {"parent": ["in", sprints]})
		frappe.db.delete("Work Item", {"title": ["in", titles]})
		frappe.db.delete("Sprint", {"project": PROJECT_NAME})
		frappe.db.commit()

	def _created_work_items(self):
		return frappe.get_all(
			"Work Item",
			filters={"title": ["in", [row["title"] for row in ROWS]]},
			fields=[
				"title",
				"work_item_type",
				"description",
				"status",
				"assignee_user",
				"reporter_user",
				"sprint",
				"project",
			],
			order_by="title",
		)

	def test_submit_creates_draft_work_items_for_reporter(self):
		doc = make_technical_research(source_work_item=self.source_work_item.name).insert()
		doc.submit()

		items = self._created_work_items()
		self.assertEqual(len(items), 2)
		for item, row in zip(items, ROWS):
			self.assertEqual(item.status, "Draft")
			self.assertFalse(item.assignee_user)
			self.assertEqual(item.reporter_user, self.reporter)
			self.assertEqual(item.sprint, self.next_sprint.name)
			self.assertEqual(item.project, self.next_sprint.project)
			self.assertEqual(item.work_item_type, row["work_item_type"])
			self.assertEqual(item.title, row["title"])
			self.assertEqual(item.description, row["description"])

	def test_submit_refused_without_reporter_setting(self):
		frappe.db.set_single_value("Frappe Agile Settings", SETTING, None)
		doc = make_technical_research(source_work_item=self.source_work_item.name).insert()

		with self.assertRaises(frappe.ValidationError) as ctx:
			doc.submit()

		self.assertIn(REPORTER_MESSAGE, str(ctx.exception))
		self.assertEqual(self._created_work_items(), [])

	def test_submit_without_creating_work_items_ignores_setting(self):
		frappe.db.set_single_value("Frappe Agile Settings", SETTING, None)
		for value in ("No", ""):
			doc = make_technical_research(
				source_work_item=self.source_work_item.name, create_work_items=value, work_item=[]
			).insert()
			doc.submit()

		self.assertEqual(self._created_work_items(), [])

	def test_source_work_item_is_mandatory(self):
		with self.assertRaises(frappe.MandatoryError):
			make_technical_research().insert()

	def test_work_item_table_is_required_when_creating_work_items(self):
		field = frappe.get_meta("Technical Research").get_field("work_item")
		self.assertEqual(field.mandatory_depends_on, 'eval: doc.create_work_items == "Yes"')

		with self.assertRaises(frappe.ValidationError):
			make_technical_research(source_work_item=self.source_work_item.name, work_item=[]).insert()

		for value in ("No", ""):
			make_technical_research(
				source_work_item=self.source_work_item.name, create_work_items=value, work_item=[]
			).insert()
