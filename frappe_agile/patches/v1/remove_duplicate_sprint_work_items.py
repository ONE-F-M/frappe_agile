# Copyright (c) 2026, One FM and contributors
# For license information, please see license.txt
"""Remove repeated Sprint Work Item rows for the same Work Item in the same sprint.

Repeated clicks on the sprint completion dialog carried the same items forward
several times, writing a full set of rows into the next sprint each time. The
copies are identical, so the earliest row of each (sprint, work item) pair is
kept and the rest are deleted. Rows of the same Work Item in different sprints
are history and are left alone.
"""

import frappe

from frappe_agile.frappe_agile.doctype.sprint.sprint import _recalculate_brought_forward


def execute():
	SprintItem = frappe.qb.DocType("Sprint Work Item")
	rows = (
		frappe.qb.from_(SprintItem)
		.select(SprintItem.name, SprintItem.parent, SprintItem.work_item)
		.where(SprintItem.parenttype == "Sprint")
		.where(SprintItem.work_item.isnotnull())
		.orderby(SprintItem.creation)
		.orderby(SprintItem.idx)
		.orderby(SprintItem.name)
	).run(as_dict=True)

	kept = set()
	to_delete = []
	affected_sprints = set()
	for row in rows:
		key = (row.parent, row.work_item)
		if key in kept:
			to_delete.append(row.name)
			affected_sprints.add(row.parent)
		else:
			kept.add(key)

	if not to_delete:
		return

	for start in range(0, len(to_delete), 500):
		frappe.db.delete("Sprint Work Item", {"name": ["in", to_delete[start : start + 500]]})

	for sprint_name in affected_sprints:
		_recalculate_brought_forward(sprint_name)
