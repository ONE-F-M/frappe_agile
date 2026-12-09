# Copyright (c) 2026, One FM and contributors
# For license information, please see license.txt
"""Create or update the Refuse Orchestrator on Task Server Script on existing sites."""

from frappe_agile.frappe_agile.custom.server_script.server_script import (
	create_server_script,
	get_server_script_json_file,
)


def execute():
	create_server_script(get_server_script_json_file("refuse_orchestrator_on_task.json"))
