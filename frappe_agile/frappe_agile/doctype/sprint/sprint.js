frappe.ui.form.on("Sprint", {
	onload(frm) {
		// Default a new sprint to the standard Wed→Tue window. Editable, so an
		// explicit override ("stated otherwise") is always respected.
		if (frm.is_new() && !frm.doc.start_date) {
			const start = _next_sprint_start();
			frm.set_value("start_date", start);
			frm.set_value("end_date", frappe.datetime.add_days(start, 6));
		}
	},

	refresh(frm) {
		frm.set_df_property("expected_velocity", "description",
			__("Auto-calculated as the sum of Story Points of all linked Work Items."));

		// Story 6: Lock completed sprint forms client-side
		if (frm.doc.status === "Completed" && !frm.is_new()) {
			frm.disable_form();
		}
	},

	validate: function(frm) {
		// Only intercept when transitioning to Completed on an existing saved document
		if (frm.doc.status === "Completed" && !frm.is_new() && !frm.doc._modal_confirmed) {
			
			// Block the native save immediately
			frappe.validated = false;

			// Fetch all Work Items linked to this sprint to determine incomplete ones
			frappe.call({
				method: "frappe.client.get_list",
				args: {
					doctype: "Work Item",
					filters: { sprint: frm.doc.name, workflow_state: ["!=", "Done"] },
					fields: ["name", "title"],
					limit_page_length: 0
				},
				callback: function (r) {
					let incomplete = r.message || [];

					if (incomplete.length === 0) {
						// Scenario A: All work items are Done — simple completion dialog
						let d = new frappe.ui.Dialog({
							title: __("Complete Sprint"),
							fields: [
								{
									fieldtype: "HTML",
									options: `<p>${__("All work items are done. Complete this sprint?")}</p>`
								}
							],
							primary_action_label: __("Complete Sprint"),
							primary_action: function () {
								d.hide();
								_trigger_save(frm);
							},
							secondary_action_label: __("Complete & Create New Sprint"),
							secondary_action: function () {
								d.hide();
								frappe.call({
									method: "frappe_agile.frappe_agile.doctype.sprint.sprint.get_or_create_target_sprint",
									args: { sprint_name: frm.doc.name },
									freeze: true,
									callback: function(r) {
										_trigger_save(frm, r.message);
									}
								});
							}
						});
						d.show();
					} else {
						// Scenario B: Some work items are not Done — ask where to move them
						let d = new frappe.ui.Dialog({
							title: __("Incomplete Work Items"),
							fields: [
								{
									fieldtype: "HTML",
									options: `<p><b>${frm.doc.name}</b> ${__("has")} <b>${incomplete.length}</b> ${__("incomplete work item(s). Where should they go?")}</p>`
								},
								{
									fieldname: "move_to",
									fieldtype: "Select",
									label: __("Move incomplete items to"),
									options: "Move to Backlog\nMove to New Sprint",
									default: "Move to Backlog",
									reqd: 1
								}
							],
							primary_action_label: __("Confirm & Complete"),
							primary_action: function (values) {
								// One carry forward per click: repeated clicks used to send
								// overlapping calls, each writing the rows into the next sprint again.
								d.get_primary_btn().prop("disabled", true);
								frappe.call({
									method: "frappe_agile.frappe_agile.doctype.sprint.sprint.handle_incomplete_items",
									args: {
										sprint: frm.doc.name,
										action: values.move_to
									},
									freeze: true,
									freeze_message: __("Moving incomplete work items..."),
									callback: function (r) {
										d.hide();
										_trigger_save(frm, r.message);
									},
									error: function () {
										d.get_primary_btn().prop("disabled", false);
									}
								});
							}
						});
						d.show();
					}
				}
			});
		}
		
		// Ensure standard Frappe script pipeline evaluates synchronously to TRUE
		return true;
	}
});

function _next_sprint_start() {
	// Wednesday on or after today. JS getDay(): Sun=0 … Wed=3 … Sat=6.
	const today = frappe.datetime.now_date();
	const d = frappe.datetime.str_to_obj(today);
	const offset = (3 - d.getDay() + 7) % 7;
	return frappe.datetime.add_days(today, offset);
}

function _trigger_save(frm, target_sprint) {
	frm.doc._modal_confirmed = true;
	frappe.validated = true;
	frm.save().then(() => {
		if (target_sprint) {
			frappe.set_route("Form", "Sprint", target_sprint).then(() => {
				// Force a fresh reload so expected_velocity reflects the
				// server-side recalculation done during handle_incomplete_items.
				cur_frm && cur_frm.reload_doc();
			});
		} else {
			frm.reload_doc();
		}
	});
}
