import json
import frappe
from frappe.custom.doctype.custom_field.custom_field import create_custom_fields
from frappe_agile.setup.workflow import create_workflows, delete_workflows
from frappe_agile.setup.assignment_rule import create_assignment_rules, delete_assignment_rules
from frappe_agile.setup.server_script import create_server_scripts, delete_server_scripts


REQUIRED_ROLES = ["Business Analyst", "Developer", "Process Owner"]

# ---------------------------------------------------------------------------
# Backlog List Filter
# ---------------------------------------------------------------------------
_BACKLOG_FILTER_NAME = "Backlog"
_BACKLOG_FILTER_DOCTYPE = "Work Item"


def create_roles():
	for role_name in REQUIRED_ROLES:
		if not frappe.db.exists("Role", role_name):
			frappe.get_doc({"doctype": "Role", "role_name": role_name}).insert(ignore_permissions=True)


def get_backlog_filters_json() -> str:
	"""Generate the filters JSON for the Backlog saved filter."""
	filters = [
		["Work Item", "sprint", "is", "not set", False],
		["Work Item", "workflow_state", "!=", "Done", False],
		["Work Item", "work_item_type", "!=", "Epic", False]
	]
	return json.dumps(filters)


def get_sprint_list_filters_json() -> str:
	"""Generate the filters JSON for the Sprint Kanban List View saved filter."""
	filters = [
		["Work Item", "sprint_status", "in", ["Active", "Draft"], False],
		["Work Item", "workflow_state", "!=", "Done", False],
		["Work Item", "work_item_type", "!=", "Epic", False]
	]
	return json.dumps(filters)


def create_list_filters():
	"""Create default List Filters for Work Item."""
	filters_to_create = [
		{
			"filter_name": _BACKLOG_FILTER_NAME,
			"reference_doctype": _BACKLOG_FILTER_DOCTYPE,
			"filters": get_backlog_filters_json()
		},
		{
			"filter_name": "Sprint Kanban List View",
			"reference_doctype": "Work Item",
			"filters": get_sprint_list_filters_json()
		}
	]

	for f in filters_to_create:
		existing = frappe.db.get_value(
			"List Filter",
			{
				"filter_name": f["filter_name"],
				"reference_doctype": f["reference_doctype"],
				"for_user": "",
			},
		)
		if existing:
			frappe.db.set_value("List Filter", existing, "filters", f["filters"])
		else:
			frappe.get_doc(
				{
					"doctype": "List Filter",
					"filter_name": f["filter_name"],
					"reference_doctype": f["reference_doctype"],
					"for_user": "",
					"filters": f["filters"],
				}
			).insert(ignore_permissions=True)


def create_sprint_board_kanban():
	"""Create standard Sprint Board Kanban Board."""
	filters_json = json.dumps([
		["Work Item", "sprint_status", "=", "Active", False],
		["Work Item", "work_item_type", "!=", "Epic", False]
	])
	
	if not frappe.db.exists("Kanban Board", "Sprint Board"):
		# In a Kanban Board, columns are added automatically based on the field if not supplied. 
		# But since the workflow state is mapped, the user already stated:
		# "we've already have kanban board with workflow state represent each board."
		# so it exists or normally gets created via UI. We still provide fallback creation.
		try:
			doc = frappe.get_doc({
				"doctype": "Kanban Board",
				"kanban_board_name": "Sprint Board",
				"reference_doctype": "Work Item",
				"field_name": "workflow_state",
				"filters": filters_json
			})
			doc.insert(ignore_permissions=True)
		except Exception:
			frappe.log_error(
				title="Failed to create Sprint Board Kanban Board",
				message=frappe.get_traceback(),
			)
	else:
		frappe.db.set_value("Kanban Board", "Sprint Board", "filters", filters_json)


def create_list_view_settings():
	"""Create or update List View Settings for Work Item to allow bulk editing."""
	if frappe.db.exists("List View Settings", "Work Item"):
		frappe.db.set_value("List View Settings", "Work Item", "allow_edit", 1)
	else:
		frappe.get_doc({
			"doctype": "List View Settings",
			"name": "Work Item",
			"allow_edit": 1,
		}).insert(ignore_permissions=True)


def delete_list_view_settings():
	"""Revert List View Settings for Work Item on uninstall."""
	if frappe.db.exists("List View Settings", "Work Item"):
		frappe.db.set_value("List View Settings", "Work Item", "allow_edit", 0)


def delete_backlog_list_filter():
	"""Remove shared List Filters on uninstall."""
	filters = frappe.db.get_all(
		"List Filter",
		filters={
			"filter_name": ["in", [_BACKLOG_FILTER_NAME, "Sprint Kanban List View"]],
			"reference_doctype": _BACKLOG_FILTER_DOCTYPE,
			"for_user": "",
		},
		fields=["name"],
	)
	for f in filters:
		frappe.delete_doc("List Filter", f.name, ignore_permissions=True, force=True)


def create_project_fields():
	"""Create the Project custom fields and the SCRUM Project Project Type that
	frappe_agile uses. Anything that already exists (e.g. created by one_fm) is
	left alone so no record is duplicated."""
	scrum_only = "eval:doc.type=='SCRUM'"
	wanted = {
		"Project Type": [
			{
				"fieldname": "type",
				"fieldtype": "Select",
				"label": "Type",
				"options": "\nSCRUM\nPersonal\nActive Repetitive",
				"insert_after": "project_type",
			},
		],
		"Project": [
			{
				"fieldname": "type",
				"fieldtype": "Data",
				"label": "Type",
				"fetch_from": "project_type.type",
				"insert_after": "project_type",
			},
			{
				"fieldname": "custom_sprint_prefix",
				"fieldtype": "Data",
				"label": "Sprint Prefix",
				"insert_after": "type",
				"depends_on": scrum_only,
				"mandatory_depends_on": scrum_only,
			},
			{
				"fieldname": "custom_show_in_roadmap",
				"fieldtype": "Select",
				"label": "Show in Roadmap",
				"options": "\nYes\nNo",
				"insert_after": "custom_sprint_prefix",
				"depends_on": scrum_only,
				"mandatory_depends_on": scrum_only,
			},
		],
	}

	missing = {}
	for dt, fields in wanted.items():
		for field in fields:
			if not frappe.db.exists("Custom Field", {"dt": dt, "fieldname": field["fieldname"]}):
				missing.setdefault(dt, []).append(field)
	if missing:
		create_custom_fields(missing)

	if not frappe.db.exists("Project Type", "SCRUM Project"):
		frappe.get_doc(
			{"doctype": "Project Type", "project_type": "SCRUM Project", "type": "SCRUM"}
		).insert(ignore_permissions=True)


def after_install():
	create_roles()
	create_workflows()
	create_assignment_rules()
	create_server_scripts()
	create_list_filters()
	create_sprint_board_kanban()
	create_list_view_settings()
	create_project_fields()
	frappe.db.commit()

def before_uninstall():
	delete_server_scripts()
	delete_assignment_rules()
	delete_backlog_list_filter()
	delete_list_view_settings()
	delete_workflows()
