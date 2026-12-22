# Copyright (c) 2026, One FM and contributors
# For license information, please see license.txt

import frappe
from frappe import _
from frappe.utils import escape_html, flt
from frappe.model.document import Document
from frappe.model.naming import make_autoname


class WorkItem(Document):

	def validate(self):
		self._set_pr_required_from_type()
		self._validate_epic_story_points()
		self._validate_sprint_status()
		self._validate_orchestrator_target()
		self._validate_blocked_by()
		self._mark_not_tested_when_pr_link_is_set()
		self._require_a_reason_to_move_a_held_item_to_pending_review()

	def onload(self):
		self.set_onload("test_gate_enforced", test_gate_mode() == "Enforce")

	def _mark_not_tested_when_pr_link_is_set(self):
		"""A Work Item with a PR link and no verdict reads Not tested, never blank."""
		if self.pr_link and not self.test_verdict:
			self.test_verdict = "Not tested"

	def _require_a_reason_to_move_a_held_item_to_pending_review(self):
		"""In enforce mode a Work Item with a Fail verdict needs a reason to move to Pending Review."""
		moving = not self.is_new() and any(
			self.get(field) == "Pending Review" and self.has_value_changed(field) for field in ("status", "workflow_state")
		)
		if not (moving and self.test_verdict == "Fail" and test_gate_mode() == "Enforce"):
			self.test_gate_reason = ""
			return
		reason = (self.test_gate_reason or "").strip()
		if not reason:
			frappe.throw(
				_("A reason is needed to move a Work Item held by the test gate to Pending Review."),
				title=_("Reason needed"),
			)
		self.flags.test_gate_reason = reason
		self.test_gate_reason = ""

	def _comment_on_a_held_move(self):
		reason = self.flags.get("test_gate_reason")
		if reason:
			self.add_comment(
				"Comment",
				_("Test gate (enforce): moved to Pending Review by hand. Reason: {0}").format(escape_html(reason)),
			)


	def _set_pr_required_from_type(self):
		"""PR Required follows the type: on for User Story and Bug, off for Epic and Task.

		Mirrors the form script for items created or edited through the API, which never
		run it. Applied on insert and when the type changes, so a manual choice on an item
		whose type stays the same is kept.
		"""
		if not (self.is_new() or self.has_value_changed("work_item_type")):
			return
		if self.work_item_type in ("User Story", "Bug"):
			self.pr_required = 1
		elif self.work_item_type in ("Epic", "Task"):
			self.pr_required = 0

	def before_save(self):
		"""
		Ensure workflow_state is kept in sync when `status` is forcefully
		changed via Kanban Board drag-and-drop.
		"""
		if self.status and self.workflow_state != self.status:
			if frappe.db.exists("Workflow State", self.status):
				self.workflow_state = self.status

	def on_update(self):
		"""
		Keep the Sprint Work Item child table in sync when the sprint
		assignment changes, then recalculate Sprint velocity.
		"""
		doc_before = self.get_doc_before_save()
		old_sprint = doc_before.sprint if doc_before else None

		if old_sprint != self.sprint:
			# Sprint assignment changed — remove from old, add to new
			if old_sprint:
				self._remove_from_sprint(old_sprint)

			if self.sprint:
				# Mark as brought forward if moved from a different sprint
				is_brought_forward = bool(old_sprint and old_sprint != self.sprint)
				self._add_to_sprint(self.sprint, is_brought_forward=is_brought_forward)
		elif self.sprint:
			# Sprint didn't change, but other fields (title, status, etc.) might have
			self._sync_with_sprint(self.sprint)

		# Update velocity on affected sprints
		from frappe_agile.frappe_agile.doctype.sprint.sprint import update_sprint_velocity
		update_sprint_velocity(self)
		self._comment_on_a_held_move()

	def on_trash(self):
		"""Remove this work item from all Sprint child tables then re-calc velocity."""
		self._remove_from_all_sprints()

		# Recalculate velocity for the affected sprint
		from frappe_agile.frappe_agile.doctype.sprint.sprint import update_sprint_velocity
		update_sprint_velocity(self)

	# ------------------------------------------------------------------
	# Private helpers — Sprint Work Item child table management
	# ------------------------------------------------------------------

	def _sync_with_sprint(self, sprint_name):
		"""
		Update the cached 'fetch_from' fields in the Sprint Work Item child table.
		This ensures the Sprint view stays accurate when the Work Item changes.
		"""
		frappe.db.set_value(
			"Sprint Work Item",
			{"parent": sprint_name, "work_item": self.name},
			{
				"work_item_type": self.work_item_type,
				"title": self.title,
				"status": self.status,
				"story_points": flt(self.story_points),
				"assignee_user": self.assignee_user,
			},
			update_modified=False,
		)

	def _add_to_sprint(self, sprint_name, is_brought_forward: bool = False):
		"""Append a row to Sprint.work_items for this work item.

		is_brought_forward: set True when the work item was previously assigned
		to a different sprint (i.e., it's being moved in, not originally scoped).
		"""
		if not frappe.db.exists("Sprint", sprint_name):
			return

		# Lock the sprint, then check with a locking read: two overlapping saves
		# would otherwise both see no row and both append one.
		frappe.db.get_value("Sprint", sprint_name, "name", for_update=True)
		SprintItem = frappe.qb.DocType("Sprint Work Item")
		if (
			frappe.qb.from_(SprintItem)
			.select(SprintItem.name)
			.where(SprintItem.parent == sprint_name)
			.where(SprintItem.work_item == self.name)
			.limit(1)
			.for_update()
		).run():
			return

		sprint_doc = frappe.get_doc("Sprint", sprint_name)

		# Clean up any empty rows from the child table first
		sprint_doc.work_items = [row for row in sprint_doc.get("work_items", []) if row.work_item]

		# Avoid duplicate rows
		if any(row.work_item == self.name for row in sprint_doc.work_items):
			return

		sprint_doc.append(
			"work_items",
			{
				"work_item": self.name,
				"work_item_type": self.work_item_type,
				"title": self.title,
				"status": self.status,
				"story_points": flt(self.story_points),
				"assignee_user": self.assignee_user,
				"is_brought_forward": 1 if is_brought_forward else 0,
			},
		)
		sprint_doc.save(ignore_permissions=True)

		# Recalculate brought-forward counts on the sprint that received this item
		if is_brought_forward:
			from frappe_agile.frappe_agile.doctype.sprint.sprint import _recalculate_brought_forward
			_recalculate_brought_forward(sprint_name)

	def _remove_from_sprint(self, sprint_name):
		"""Remove the row for this work item from Sprint.work_items.
		Completed sprints are frozen — their child table is never modified."""
		sprint_status = frappe.db.get_value("Sprint", sprint_name, "status")
		if sprint_status == "Completed":
			return
		frappe.db.delete("Sprint Work Item", {"parent": sprint_name, "work_item": self.name})

	def _remove_from_all_sprints(self):
		"""Remove this work item from every Sprint's child table."""
		frappe.db.delete("Sprint Work Item", {"work_item": self.name})

	def _validate_epic_story_points(self):
		"""Epics cannot have story points — they are containers, not work items."""
		if self.work_item_type == "Epic" and flt(self.story_points):
			frappe.throw(
				_("Story Points cannot be set for Epics. Story points should only be assigned to actual work items."),
				title=_("Invalid Story Points"),
			)

	def _validate_orchestrator_target(self):
		"""An Epic cannot be handed to the orchestrator.

		Epics are containers, not schedulable work — the same reason they carry no
		story points and need no sprint. The orchestrator is given something to
		implement, so flagging a container would hand it a Work Item with nothing
		to do.
		"""
		if self.orchestrator and self.work_item_type == "Epic":
			frappe.throw(
				_("An Epic cannot be assigned to the orchestrator. Epics are containers — flag the individual Work Items inside it instead."),
				title=_("Invalid Orchestrator Target"),
			)

	def _validate_blocked_by(self):
		"""Blocked By must point to a real, schedulable Work Item.

		Epics are containers, not schedulable work \u2014 the same reason they carry
		no story points, need no sprint, and cannot be handed to the orchestrator \u2014
		so one cannot block another item. A Work Item also cannot block itself.
		"""
		if not self.blocked_by:
			return

		if self.blocked_by == self.name:
			frappe.throw(
				_("A Work Item cannot be blocked by itself."),
				title=_("Invalid Blocked By"),
			)

		blocked_by_type = frappe.db.get_value("Work Item", self.blocked_by, "work_item_type")
		if blocked_by_type == "Epic":
			frappe.throw(
				_("An Epic cannot be used as a blocker. Epics are containers \u2014 select the individual Work Item that is actually blocking this one."),
				title=_("Invalid Blocked By"),
			)

	def _validate_sprint_status(self):
		"""Ensure the Work Item cannot be linked to a Completed Sprint, 
		and cannot be modified if it already belongs to a Completed Sprint."""
		
		# 1. Prevent moving to or saving against a currently Completed sprint
		if self.sprint:
			sprint_status = frappe.db.get_value("Sprint", self.sprint, "status")
			if sprint_status == "Completed":
				frappe.throw(
					_("Cannot assign or update Work Item against Sprint <b>{0}</b> because it is already Completed.").format(self.sprint),
					title=_("Sprint Completed")
				)


# ---------------------------------------------------------------------------
# Module-level helper called via doc_events in hooks.py
# ---------------------------------------------------------------------------


def test_gate_mode():
	"""The test gate mode in Frappe Agile Settings: Off, Observe or Enforce. Observe when none is set."""
	return frappe.db.get_single_value("Frappe Agile Settings", "test_gate_mode") or "Observe"


def sync_status_from_workflow(doc, method=None):
	"""
	Keep the ``status`` Select field in sync with ``workflow_state``.

	When a state transition fires (via Frappe Workflow or the BPMN
	engine), ``workflow_state`` is updated but ``status`` is not
	automatically mirrored.  This hook bridges that gap so both
	fields always reflect the same value.

	Direction: workflow_state  →  status
	(The ``before_save`` hook on the controller handles the reverse
	direction for Kanban drag-and-drop: status → workflow_state.)
	"""
	if not doc.workflow_state:
		return

	# Read valid options from the DocType meta so we never drift
	# out of sync with the actual field definition.
	meta = frappe.get_meta("Work Item")
	status_field = meta.get_field("status")
	valid_statuses = {s.strip() for s in (status_field.options or "").split("\n") if s.strip()}

	if doc.workflow_state in valid_statuses and doc.status != doc.workflow_state:
		doc.status = doc.workflow_state


@frappe.whitelist()
def get_assignable_users(project=None):
	"""Who a Work Item may be assigned to: the users on its project.

	A project's Users table is the one list that decides this. With no project
	to go by — the list view and the priority board filter across every item —
	it is everyone who is on any project, since whoever ends up assigned has to
	be on the project the item belongs to. A project that names nobody offers
	nobody; that is the project's configuration to fix, not a gap to paper over
	with a different list.
	"""
	frappe.has_permission("Work Item", throw=True)
	filters = {"parenttype": "Project"}
	if project:
		filters["parent"] = project
	return sorted(set(frappe.get_all("Project User", filters=filters, pluck="user")))
