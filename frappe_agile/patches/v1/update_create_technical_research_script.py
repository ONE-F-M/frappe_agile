# Copyright (c) 2026, One FM and contributors
# For license information, please see license.txt
"""Update the Create Technical Research Server Script on existing sites."""

from frappe_agile.frappe_agile.custom.server_script.server_script import (
	create_server_script,
	get_server_script_json_file,
)


def execute():
	create_server_script(get_server_script_json_file("create_technical_research.json"))
