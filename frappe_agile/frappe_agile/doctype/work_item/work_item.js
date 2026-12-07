// Copyright (c) 2026, One FM and contributors
// For license information, please see license.txt

frappe.ui.form.on("Work Item", {
	// Filter Epic link field to only show Work Items of type 'Epic'
	epic: function (frm) {
		frm.fields_dict.epic.get_query = function () {
			return {
				filters: {
					work_item_type: "Epic",
				},
			};
		};
	},

	// Filter Blocked By link field to exclude Epics and the current record itself
	blocked_by: function (frm) {
		frm.fields_dict.blocked_by.get_query = function () {
			return {
				filters: {
					work_item_type: ["!=", "Epic"],
					name: ["!=", frm.doc.name],
				},
			};
		};
	},

	setup: function (frm) {
		frm.set_query("work_item_template", function () {
			return {
				filters: {
					disabled: 0,
				},
			};
		});

		// Filter Project to only show SCRUM projects
		frm.set_query("project", function () {
			return {
				filters: {
					project_type: "SCRUM Project",
				},
			};
		});

		// Sprint is deliberately unfiltered — every Sprint is offered regardless of
		// status or project. _validate_sprint_status() in work_item.py is the single
		// source of truth for which Sprints a Work Item may actually be saved against.

		apply_assignee_filter(frm);
		apply_reviewer_filter(frm);
	},

	project: function (frm) {
		// The offered assignees depend on the project, and setup ran before it was
		// picked — so that filter has to be built again whenever it changes. The
		// reviewers do not depend on the project.
		apply_assignee_filter(frm);
	},

	onload: function (frm) {
		if (frm.is_new() && !frm.doc.work_item_template) {
			frappe.db.get_value("Work Item Template", { default_template: 1, disabled: 0 }, "name").then(r => {
				if (r && r.message && r.message.name) {
					// This automatically triggers the work_item_template change handler
					frm.set_value("work_item_template", r.message.name);
				}
			});
		}
	},

	work_item_template: function (frm) {
		if (frm.doc.work_item_template) {
			frappe.db.get_value("Work Item Template", frm.doc.work_item_template, "description").then(r => {
				if (r && r.message && r.message.description) {
					frm.set_value("description", r.message.description);
				}
			});
		}
	},

	refresh: function (frm) {
		// Apply epic filter on form load too
		frm.fields_dict.epic.get_query = function () {
			return {
				filters: {
					work_item_type: "Epic",
				},
			};
		};

		// Apply blocked_by filter on form load too, so the filter survives form reload
		frm.fields_dict.blocked_by.get_query = function () {
			return {
				filters: {
					work_item_type: ["!=", "Epic"],
					name: ["!=", frm.doc.name],
				},
			};
		};

		// Add "Add Rejection Note" button when in Rejected state
		if (frm.doc.workflow_state === "Rejected") {
			frm.add_custom_button(__("Add Rejection Note"), function () {
				frappe.prompt(
					[
						{
							label: __("Reason for Rejection"),
							fieldname: "reason",
							fieldtype: "Small Text",
							reqd: 1,
						},
					],
					(values) => {
						const row = frm.add_child("rejection_notes");
						row.date = frappe.datetime.get_today();
						row.reason_for_rejection = values.reason;
						frm.refresh_field("rejection_notes");
						frm.save();
					},
					__("Add Rejection Note"),
					__("Add")
				);
			});
		}

		const { status, pr_link, assignee_user, reporter_user } = frm.doc;
		const isOwner = [assignee_user, reporter_user].includes(frappe.session.user);
		if (status === "In Progress" && !pr_link && isOwner) {
			frm.events.add_run_again_button(frm);
		}
	},

	add_run_again_button: async function (frm) {
		const orchestratorRuns = await frappe.db.count("BPMN Process Instance", {
			filters: {
				context_doctype: "Work Item",
				context_docname: frm.doc.name,
				process_model: ["like", "Orchestrator Agent%"],
			},
		});
		if (orchestratorRuns) {
			frm.add_custom_button(__("Run Orchestrator Again"), async () => {
				try {
					await frappe.xcall(
						"frappe_agile.frappe_agile.doctype.work_item.work_item.run_orchestrator_again",
						{ work_item: frm.doc.name }
					);
					frappe.show_alert({ message: __("Orchestrator started again"), indicator: "green" });
					frm.reload_doc();
				} catch (e) {
					frm.reload_doc();
				}
			});
		}
	},

	work_item_type: function (frm) {
		// Clear epic, sprint and orchestrator fields when type switches to Epic.
		// _validate_orchestrator_target() in work_item.py rejects an orchestrator
		// Epic on save; clearing it here means the user never reaches that error.
		if (frm.doc.work_item_type === "Epic") {
			frm.set_value("epic", null);
			frm.set_value("sprint", null);
			frm.set_value("orchestrator", 0);
		}

		// PR Required follows the type on new and saved documents alike.
		if (["User Story", "Bug"].includes(frm.doc.work_item_type)) {
			frm.set_value("pr_required", 1);
		} else if (["Epic", "Task"].includes(frm.doc.work_item_type)) {
			frm.set_value("pr_required", 0);
		}
	},

});

// Offer Assignee User only to the users on the item's project. Without a
// project yet, to anyone who is on some project.
function apply_assignee_filter(frm) {
	frappe.call({
		method: "frappe_agile.frappe_agile.doctype.work_item.work_item.get_assignable_users",
		args: { project: frm.doc.project || "" },
		callback: function (r) {
			const users = r.message || [];
			frm.set_query("assignee_user", () => ({ filters: { name: ["in", users] } }));

			if (users.length) {
				return;
			}
			// An empty list is a configuration gap, not a state to puzzle over —
			// name the place to fix.
			const message = frm.doc.project
				? __("Project {0} has no users. Add them in its Users table to enable Assignee selection.", [
						`<a href="/app/project/${encodeURIComponent(frm.doc.project)}">${frappe.utils.escape_html(frm.doc.project)}</a>`,
				  ])
				: __("No project has any users yet. Add users to a project to enable Assignee selection.");
			frappe.show_alert({ message: message, indicator: "orange" }, 10);
		},
	});
}

// Offer PR Reviewer User only to the Development Team. Reviewing is the team's
// job wherever the work came from, and the GitHub webhook resolves a reviewer
// through that same table — so the picker offers what the webhook can write.
function apply_reviewer_filter(frm) {
	frappe.call({
		method: "frappe_agile.frappe_agile.doctype.frappe_agile_settings.frappe_agile_settings.get_development_team_users",
		callback: function (r) {
			const users = r.message || [];
			frm.set_query("pr_reviewer_user", () => ({ filters: { name: ["in", users] } }));

			if (!users.length) {
				frappe.show_alert(
					{
						message: __(
							"The Development Team is empty. Add its members in {0} to enable PR Reviewer selection.",
							[
								`<a href="/app/frappe-agile-settings">${__("Frappe Agile Settings")}</a>`,
							]
						),
						indicator: "orange",
					},
					10
				);
			}
		},
	});
}
