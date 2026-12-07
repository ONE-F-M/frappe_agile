# Copyright (c) 2026, One FM and contributors
# For license information, please see license.txt

"""Work Item tests.

Covers the `orchestrator` flag: the flag that tells the Software Development
process to take the orchestrator path instead of assigning the item to a person.
"""

import frappe
from frappe.tests.utils import FrappeTestCase
from frappe.utils import add_days, today

from frappe_agile.frappe_agile.doctype.work_item.work_item import run_orchestrator_again

TEST_PREFIX = "WIORCH"
TEST_PROJECT = "Test Work Item Orchestrator Project"
TITLE_PREFIX = "Test Work Item Orchestrator"


class TestWorkItem(FrappeTestCase):
	@classmethod
	def setUpClass(cls):
		super().setUpClass()
		cls._cleanup()
		cls.project = cls._test_project()
		cls.sprint = cls._test_sprint()

	@classmethod
	def tearDownClass(cls):
		cls._cleanup()
		super().tearDownClass()

	# ------------------------------------------------------------------
	# Fixtures
	# ------------------------------------------------------------------

	@classmethod
	def _cleanup(cls):
		"""Work Items first — Sprint Work Item rows hang off them."""
		frappe.db.delete("Work Item", {"title": ("like", f"{TITLE_PREFIX}%")})
		sprints = frappe.get_all("Sprint", {"sprint_prefix": TEST_PREFIX}, pluck="name")
		if sprints:
			frappe.db.delete("Sprint Work Item", {"parent": ("in", sprints)})
			frappe.db.delete("Sprint", {"sprint_prefix": TEST_PREFIX})
		frappe.db.commit()

	@classmethod
	def _test_project(cls):
		"""`sprint_prefix` on Sprint is a fetch_from of the Project's prefix, so a
		Sprint can only get TEST_PREFIX by hanging off a Project that carries it."""
		existing = frappe.db.get_value("Project", {"project_name": TEST_PROJECT}, "name")
		if existing:
			frappe.db.set_value("Project", existing, "custom_sprint_prefix", TEST_PREFIX)
			return existing

		project = frappe.get_doc(
			{
				"doctype": "Project",
				"project_name": TEST_PROJECT,
				"custom_sprint_prefix": TEST_PREFIX,
			}
		)
		project.insert(ignore_permissions=True)
		frappe.db.commit()
		return project.name

	@classmethod
	def _test_sprint(cls):
		"""Every non-Epic Work Item needs an Active or Draft Sprint to save at all."""
		start = today()
		sprint = frappe.get_doc(
			{
				"doctype": "Sprint",
				"sprint_prefix": TEST_PREFIX,
				"project": cls.project,
				"status": "Draft",
				"start_date": start,
				"end_date": add_days(start, 14),
				"sprint_goal": "Test Sprint Goal",
			}
		)
		sprint.insert(ignore_permissions=True)
		frappe.db.commit()
		return sprint.name

	def _work_item(self, title, **kwargs):
		values = {
			"doctype": "Work Item",
			"work_item_type": "User Story",
			"title": f"{TITLE_PREFIX} {title}",
			"sprint": self.sprint,
			"status": "Open",
			"workflow_state": "Open",
			# Explicit, and not incidental: leaving this unset makes a second save
			# fail inside _sync_with_sprint on a pre-existing NULL story_points bug
			# that has nothing to do with the orchestrator flag.
			"story_points": 3,
		}
		values.update(kwargs)
		doc = frappe.get_doc(values)
		doc.insert(ignore_permissions=True)
		return doc

	# ------------------------------------------------------------------
	# The field exists and is a real Check
	# ------------------------------------------------------------------

	def test_orchestrator_field_exists_as_a_check(self):
		field = frappe.get_meta("Work Item").get_field("orchestrator")
		self.assertIsNotNone(field, "Work Item has no `orchestrator` field")
		self.assertEqual(field.fieldtype, "Check")

	def test_orchestrator_defaults_to_off(self):
		"""No existing item becomes an orchestrator item just by being saved."""
		item = self._work_item("defaults off")
		self.assertFalse(item.orchestrator)

	def test_orchestrator_persists_when_set(self):
		item = self._work_item("flag persists", orchestrator=1)
		item.reload()
		self.assertTrue(item.orchestrator)

	# ------------------------------------------------------------------
	# The orchestrator is the assignee
	# ------------------------------------------------------------------

	def test_human_assignee_survives_when_orchestrator_is_off(self):
		"""The clearing is scoped to the flag — normal assignment is untouched."""
		item = self._work_item("keeps assignee", assignee_user="Administrator")
		item.reload()
		self.assertEqual(item.assignee_user, "Administrator")

	def test_clearing_the_flag_lets_a_human_be_assigned_again(self):
		item = self._work_item("handed back", orchestrator=1)
		item.orchestrator = 0
		item.assignee_user = "Administrator"
		item.save(ignore_permissions=True)
		item.reload()
		self.assertEqual(item.assignee_user, "Administrator")

	# ------------------------------------------------------------------
	# An Epic is a container, not something to implement
	# ------------------------------------------------------------------

	def test_an_epic_cannot_be_flagged_orchestrator(self):
		with self.assertRaises(frappe.ValidationError):
			frappe.get_doc(
				{
					"doctype": "Work Item",
					"work_item_type": "Epic",
					"title": f"{TITLE_PREFIX} epic rejected",
					"orchestrator": 1,
				}
			).insert(ignore_permissions=True)

	def test_an_epic_without_the_flag_still_saves(self):
		"""The guard must not catch the ordinary Epic path."""
		epic = frappe.get_doc(
			{
				"doctype": "Work Item",
				"work_item_type": "Epic",
				"title": f"{TITLE_PREFIX} epic allowed",
			}
		)
		epic.insert(ignore_permissions=True)
		self.assertFalse(epic.orchestrator)

	def test_retyping_a_flagged_item_to_epic_is_rejected(self):
		"""The guard holds on update, not just on insert."""
		item = self._work_item("retyped to epic", orchestrator=1)
		item.work_item_type = "Epic"
		item.epic = None
		item.sprint = None
		with self.assertRaises(frappe.ValidationError):
			item.save(ignore_permissions=True)

	# ------------------------------------------------------------------
	# pr_required defaults for API / agent-created items
	# ------------------------------------------------------------------

	def test_new_user_story_defaults_pr_required_on(self):
		item = self._work_item("pr required user story", work_item_type="User Story")
		self.assertEqual(item.pr_required, 1)

	def test_new_bug_defaults_pr_required_on(self):
		item = self._work_item("pr required bug", work_item_type="Bug")
		self.assertEqual(item.pr_required, 1)

	def test_new_task_defaults_pr_required_off(self):
		item = self._work_item("pr required task", work_item_type="Task")
		self.assertEqual(item.pr_required, 0)

	def test_new_epic_defaults_pr_required_off(self):
		epic = frappe.get_doc(
			{
				"doctype": "Work Item",
				"work_item_type": "Epic",
				"title": f"{TITLE_PREFIX} pr required epic",
			}
		)
		epic.insert(ignore_permissions=True)
		self.assertEqual(epic.pr_required, 0)

	def test_existing_user_story_updated_with_pr_required_off_stays_off(self):
		"""With the type unchanged, a manual choice on a saved item is kept."""
		item = self._work_item("pr required update", work_item_type="User Story")
		self.assertEqual(item.pr_required, 1)
		item.pr_required = 0
		item.save(ignore_permissions=True)
		item.reload()
		self.assertEqual(item.pr_required, 0)

	def test_retyping_to_user_story_turns_pr_required_on(self):
		item = self._work_item("pr required retype on", work_item_type="Task")
		self.assertEqual(item.pr_required, 0)
		item.work_item_type = "User Story"
		item.save(ignore_permissions=True)
		item.reload()
		self.assertEqual(item.pr_required, 1)

	def test_retyping_to_task_turns_pr_required_off(self):
		item = self._work_item("pr required retype off", work_item_type="Bug")
		self.assertEqual(item.pr_required, 1)
		item.work_item_type = "Task"
		item.save(ignore_permissions=True)
		item.reload()
		self.assertEqual(item.pr_required, 0)

	def test_a_developer_can_read_a_work_item(self):
		"""The Developer role reads Work Items but cannot change them."""
		if not frappe.db.exists("Role", "Developer"):
			frappe.get_doc({"doctype": "Role", "role_name": "Developer"}).insert(ignore_permissions=True)

		email = "test.work.item.developer@example.com"
		if frappe.db.exists("User", email):
			frappe.delete_doc("User", email, force=True, ignore_permissions=True)
		user = frappe.get_doc(
			{
				"doctype": "User",
				"email": email,
				"first_name": "Test Work Item Developer",
				"send_welcome_email": 0,
				"roles": [{"role": "Developer"}],
			}
		)
		user.insert(ignore_permissions=True)
		self.addCleanup(frappe.delete_doc, "User", email, force=True, ignore_permissions=True)

		self.assertIs(frappe.has_permission("Work Item", "read", user=email), True)
		self.assertIs(frappe.has_permission("Work Item", "write", user=email), False)

	# ------------------------------------------------------------------
	# Run Orchestrator Again
	# ------------------------------------------------------------------

	def _patch_processa(self, instances, send_result=None):
		"""Patch the instance lookup and the processa calls for this test; returns the send and retry mocks."""
		from unittest.mock import patch

		self.enterContext(patch("frappe.get_list", return_value=[frappe._dict(i) for i in instances]))
		send = self.enterContext(patch("processa.api.instances.send_message", return_value=send_result or {}))
		retry = self.enterContext(
			patch("processa.api.instances.retry_failed_step", return_value={"status": "Active"})
		)
		return send, retry

	def test_run_again_sends_the_message_to_a_waiting_run(self):
		item = self._work_item("run again waiting", orchestrator=1, assignee_user="Administrator")
		send, retry = self._patch_processa([{"name": "inst1", "status": "Active"}], {"caught": True})
		result = run_orchestrator_again(item.name)
		send.assert_called_once_with("work_item:run_again", instance_name="inst1")
		retry.assert_not_called()
		self.assertTrue(result["caught"])

	def test_run_again_retries_an_errored_run(self):
		item = self._work_item("run again errored", orchestrator=1, reporter_user="Administrator")
		send, retry = self._patch_processa([{"name": "inst2", "status": "Errored"}])
		result = run_orchestrator_again(item.name)
		self.assertEqual(retry.call_args.args[0], "inst2")
		send.assert_not_called()
		self.assertEqual(result["status"], "Active")

	def test_run_again_refuses_when_the_run_is_not_waiting(self):
		item = self._work_item("run again not waiting", orchestrator=1, assignee_user="Administrator")
		self._patch_processa([{"name": "inst3", "status": "Active"}], {"caught": False})
		with self.assertRaises(frappe.ValidationError):
			run_orchestrator_again(item.name)

	def test_run_again_refuses_when_there_is_no_run(self):
		item = self._work_item("run again no run", orchestrator=1, assignee_user="Administrator")
		send, _retry = self._patch_processa([])
		with self.assertRaises(frappe.ValidationError):
			run_orchestrator_again(item.name)
		send.assert_not_called()

	def test_run_again_refuses_a_user_who_is_not_assignee_or_reporter(self):
		item = self._work_item("run again stranger", orchestrator=1, reporter_user="Guest")
		send, retry = self._patch_processa([{"name": "inst4", "status": "Active"}], {"caught": True})
		with self.assertRaises(frappe.PermissionError):
			run_orchestrator_again(item.name)
		send.assert_not_called()
		retry.assert_not_called()

	def test_run_again_refuses_an_item_without_the_orchestrator(self):
		item = self._work_item("run again no orchestrator", assignee_user="Administrator")
		send, _retry = self._patch_processa([{"name": "inst5", "status": "Active"}], {"caught": True})
		with self.assertRaises(frappe.ValidationError):
			run_orchestrator_again(item.name)
		send.assert_not_called()


STATUS_BEFORE_TESTING = [
	"Draft", "Open", "In Progress", "PR Created", "Pending Review", "Changes Requested", "In Staging", "Rejected", "Done",
]
# The Work Item workflow is inactive and must stay exactly as it is: In Testing is a status, not a workflow transition.
WORKFLOW_TRANSITIONS = [
	("Changes Requested", "Restart Work", "Pending Action Plan"),
	("In Progress", "Create Action Plan", "Pending Action Plan"),
	("In Staging", "Accept", "Done"),
	("In Staging", "Reject", "Rejected"),
	("Open", "Start Work", "In Progress"),
	("Open", "Start Work", "In Progress"),
	("Pending Action Plan", "Approve Plan", "Pending Execution"),
	("Pending Execution", "Execute Work Item", "Pending PR"),
	("Pending PR", "Assign Reviewer", "Pending Review"),
	("Pending Review", "Merge PR", "In Staging"),
	("Pending Review", "Request Changes", "Changes Requested"),
	("Rejected", "Restart Work", "In Progress"),
]


class TestWorkItemTesting(FrappeTestCase):
	"""The In Testing status and the test result fields (the Testing section) of the Work Item form."""

	def test_the_status_select_has_in_testing_and_keeps_every_other_option(self):
		options = [o.strip() for o in frappe.get_meta("Work Item").get_field("status").options.split("\n") if o.strip()]
		self.assertIn("In Testing", options)
		self.assertEqual(sorted(set(options) - {"In Testing"}), sorted(STATUS_BEFORE_TESTING))

	def test_the_testing_section_holds_the_two_read_only_result_fields(self):
		fields = frappe.get_meta("Work Item").fields
		names = [f.fieldname for f in fields]
		start = names.index("testing_section")
		end = next((i for i in range(start + 1, len(fields)) if fields[i].fieldtype == "Section Break"), len(fields))
		self.assertEqual(fields[start].label, "Testing")
		self.assertEqual([f.fieldname for f in fields[start + 1 : end] if f.fieldtype != "Column Break"], ["test_verdict", "test_run"])
		verdict, run = frappe.get_meta("Work Item").get_field("test_verdict"), frappe.get_meta("Work Item").get_field("test_run")
		self.assertEqual((verdict.fieldtype, run.fieldtype, run.options), ("Select", "Link", "A2A Task"))
		self.assertEqual((verdict.read_only, run.read_only), (1, 1))
		self.assertEqual([o for o in verdict.options.split("\n") if o], ["Pass", "Fail", "Could not test", "Error"])

	def test_the_testing_section_uses_a_column_break_so_it_stacks_on_a_phone(self):
		"""Frappe lays a Section Break's columns side by side on a desktop and stacks them below 768px, with no width of their own."""
		fields = frappe.get_meta("Work Item").fields
		names = [f.fieldname for f in fields]
		block = fields[names.index("testing_section") : names.index("test_run") + 1]
		self.assertEqual([f.fieldtype for f in block], ["Section Break", "Select", "Column Break", "Link"])

	def test_the_in_testing_workflow_state_exists_after_the_migrate_hook_runs(self):
		from frappe_agile.setup.workflow import create_workflows

		frappe.db.delete("Workflow State", {"name": "In Testing"})
		create_workflows()
		self.assertTrue(frappe.db.exists("Workflow State", "In Testing"))

	def test_a_work_item_whose_workflow_state_is_in_testing_gets_that_status(self):
		from frappe_agile.frappe_agile.doctype.work_item.work_item import sync_status_from_workflow

		doc = frappe._dict(workflow_state="In Testing", status="PR Created")
		sync_status_from_workflow(doc)
		self.assertEqual(doc.status, "In Testing")

	def test_the_migrate_hook_changes_no_existing_work_item(self):
		from frappe_agile.setup.workflow import create_workflows

		def snapshot():
			return frappe.db.sql("select name, status, workflow_state from `tabWork Item` order by name")

		before = snapshot()
		create_workflows()
		self.assertEqual(snapshot(), before)

	def test_the_work_item_workflow_is_still_inactive_with_the_same_transitions(self):
		from frappe_agile.frappe_agile.custom.workflow.workflow import get_workflow_json_file

		workflow = get_workflow_json_file("work_item.json")
		self.assertEqual(workflow["is_active"], 0)
		self.assertEqual(
			sorted((t["state"], t["action"], t["next_state"]) for t in workflow["transitions"]), sorted(WORKFLOW_TRANSITIONS)
		)
		self.assertNotIn("In Testing", [state["state"] for state in workflow["states"]])
