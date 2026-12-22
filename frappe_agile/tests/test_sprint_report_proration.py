# Copyright (c) 2026, One FM and contributors
# For license information, please see license.txt

"""Working-day proration in the two sprint performance reports.

A velocity target is earned over the days a person could actually work: the
sprint's calendar days, less their weekly offs, less public holidays, less
approved leave. These tests cover the public-holiday half of that, the leave
half, and the rule that a day off is never charged twice.

The sprint under test is the standard Wed → Tue window of 26 Aug – 1 Sep 2026,
against a Holiday List whose weekly offs are Friday and Saturday and which
carries one public holiday, Thursday 27 Aug:

    Wed 26  working        Sun 30  working
    Thu 27  public holiday Mon 31  working
    Fri 28  weekly off     Tue  1  working
    Sat 29  weekly off

7 calendar days − 2 weekly offs = 5 working days, one of them a public holiday.

Fixtures are torn down by name rather than by rollback: inserting an Employee
commits part-way through, so a rollback leaves records behind.
"""

from __future__ import annotations

import unittest

import frappe
from frappe.tests.utils import FrappeTestCase
from frappe.utils import add_days, flt, getdate

from frappe_agile.frappe_agile.report.proration import (
	SPRINT_WORKING_DAYS,
	as_list,
	get_period_breakdown,
	get_proration,
	get_target,
	merge_periods,
)
from frappe_agile.frappe_agile.report.sprint_report_per_business_analyst.sprint_report_per_business_analyst import (
	execute as business_analyst_report,
	business_analyst_options,
)
from frappe_agile.frappe_agile.report.sprint_report_per_developer.sprint_report_per_developer import (
	execute as developer_report,
)

PREFIX = "_Test Proration"
HOLIDAY_LIST = f"{PREFIX} Holiday List"
LEAVE_TYPE = f"{PREFIX} Leave"
LEAVE_TYPE_INCL_HOLIDAY = f"{PREFIX} Leave Incl Holidays"
PROJECT = f"{PREFIX} Project"
OFF_ROADMAP_PROJECT = f"{PREFIX} Project Off Roadmap"
SCRUM_PROJECT_TYPE = "SCRUM Project"
SPRINT_PREFIX = "PRORATE"
TITLE_PREFIX = f"{PREFIX} Item"

DEV_USER = "_test_proration_dev@example.com"
SM_USER = "_test_proration_sm@example.com"
# A User with no Employee record at all — nothing to prorate against.
UNLINKED_USER = "_test_proration_unlinked@example.com"

# The sprint under test, and the following week which has no public holiday.
PERIOD = ("2026-08-26", "2026-09-01")
CLEAN_PERIOD = ("2026-09-02", "2026-09-08")
PUBLIC_HOLIDAY = "2026-08-27"

WORKING_DAYS = 5
DEV_VELOCITY = 80.0
BA_VELOCITY = 100.0


class TestSprintReportProration(FrappeTestCase):
	@classmethod
	def setUpClass(cls):
		if "hrms" not in frappe.get_installed_apps():
			raise unittest.SkipTest("needs HRMS")
		super().setUpClass()
		# Employees need a Department and a default Company, which only exist
		# once the ERPNext setup wizard has run on the site.
		if not frappe.db.count("Department") or not frappe.db.get_single_value(
			"Global Defaults", "default_company"
		):
			raise unittest.SkipTest("needs a site set up with a Company and Departments")
		cls._cleanup()
		cls._make_holiday_list()
		cls._make_leave_types()
		cls.dev_employee = cls._make_employee(DEV_USER)
		cls.sm_employee = cls._make_employee(SM_USER)
		cls._make_user(UNLINKED_USER)
		cls.project = cls._make_project()
		cls.previous_velocities = cls._set_velocities(DEV_VELOCITY, BA_VELOCITY)
		cls.previous_team = cls._set_development_team([DEV_USER, UNLINKED_USER])
		frappe.db.commit()

	@classmethod
	def tearDownClass(cls):
		cls._set_development_team(cls.previous_team)
		cls._set_velocities(*cls.previous_velocities)
		cls._cleanup()
		super().tearDownClass()

	def tearDown(self):
		# Leave and sprints are per-test; the calendar and the people are not.
		self._delete_leave_applications()
		self._delete_sprints()
		frappe.db.commit()

	# ------------------------------------------------------------------
	# Fixtures
	# ------------------------------------------------------------------

	@classmethod
	def _cleanup(cls):
		cls._delete_leave_applications()
		cls._delete_sprints()
		cls._delete_project()

		for user in (DEV_USER, SM_USER, UNLINKED_USER):
			for name in frappe.get_all("Employee", {"user_id": user}, pluck="name"):
				frappe.delete_doc("Employee", name, force=True, ignore_permissions=True)
			if frappe.db.exists("User", user):
				frappe.delete_doc("User", user, force=True, ignore_permissions=True)
		cls._delete_contacts()

		for leave_type in (LEAVE_TYPE, LEAVE_TYPE_INCL_HOLIDAY):
			if frappe.db.exists("Leave Type", leave_type):
				frappe.delete_doc("Leave Type", leave_type, force=True, ignore_permissions=True)

		if frappe.db.exists("Holiday List", HOLIDAY_LIST):
			frappe.delete_doc("Holiday List", HOLIDAY_LIST, force=True, ignore_permissions=True)

		frappe.db.commit()

	@classmethod
	def _delete_leave_applications(cls):
		employees = frappe.get_all(
			"Employee", {"user_id": ("in", [DEV_USER, SM_USER, UNLINKED_USER])}, pluck="name"
		)
		if employees:
			frappe.db.delete("Leave Application", {"employee": ("in", employees)})

	@classmethod
	def _delete_sprints(cls):
		frappe.db.delete("Work Item", {"title": ("like", f"{TITLE_PREFIX}%")})
		sprints = frappe.get_all("Sprint", {"sprint_prefix": SPRINT_PREFIX}, pluck="name")
		if sprints:
			frappe.db.delete("Sprint Work Item", {"parent": ("in", sprints)})
			frappe.db.delete("Sprint", {"sprint_prefix": SPRINT_PREFIX})

	@classmethod
	def _delete_contacts(cls):
		"""Saving a User or an Employee creates a Contact, and deleting them
		leaves it behind. A second run then trips over the duplicate email."""
		# One Contact comes from the User, another from the Employee, and neither
		# carries a link back — the shared first name is what identifies them.
		first_names = [user.split("@")[0] for user in (DEV_USER, SM_USER, UNLINKED_USER)]
		for contact in frappe.get_all("Contact", {"first_name": ("in", first_names)}, pluck="name"):
			if frappe.db.exists("Contact", contact):
				frappe.delete_doc("Contact", contact, force=True, ignore_permissions=True)

	@classmethod
	def _delete_project(cls):
		for project_name in (PROJECT, OFF_ROADMAP_PROJECT):
			project = frappe.db.get_value("Project", {"project_name": project_name}, "name")
			if project:
				frappe.delete_doc("Project", project, force=True, ignore_permissions=True)

	@classmethod
	def _make_holiday_list(cls):
		"""Friday and Saturday off, plus one public holiday on Thursday 27 Aug."""
		holiday_list = frappe.get_doc(
			{
				"doctype": "Holiday List",
				"holiday_list_name": HOLIDAY_LIST,
				"from_date": "2026-08-01",
				"to_date": "2026-09-30",
			}
		)

		day = getdate("2026-08-01")
		while day <= getdate("2026-09-30"):
			if day.weekday() in (4, 5):  # Friday, Saturday
				holiday_list.append(
					"holidays",
					{"holiday_date": day, "description": day.strftime("%A"), "weekly_off": 1},
				)
			day = add_days(day, 1)

		holiday_list.append(
			"holidays",
			{"holiday_date": PUBLIC_HOLIDAY, "description": "Test Public Holiday", "weekly_off": 0},
		)
		holiday_list.insert(ignore_permissions=True)

	@classmethod
	def _make_leave_types(cls):
		for leave_type, include_holiday in (
			(LEAVE_TYPE, 0),
			(LEAVE_TYPE_INCL_HOLIDAY, 1),
		):
			frappe.get_doc(
				{
					"doctype": "Leave Type",
					"leave_type_name": leave_type,
					# Leave without pay needs no allocation to be applied for.
					"is_lwp": 1,
					"include_holiday": include_holiday,
				}
			).insert(ignore_permissions=True)

	@classmethod
	def _make_user(cls, user):
		if frappe.db.exists("User", user):
			return
		frappe.get_doc(
			{
				"doctype": "User",
				"email": user,
				"first_name": user.split("@")[0],
				"send_welcome_email": 0,
			}
		).insert(ignore_permissions=True)

	@classmethod
	def _make_employee(cls, user):
		"""An Employee on the test Holiday List, linked to *user*.

		The extra name and salary fields are mandatory on this site's Employee.
		"""
		cls._make_user(user)
		employee = frappe.get_doc(
			{
				"doctype": "Employee",
				"first_name": user.split("@")[0],
				"last_name": "Proration",
				"company": frappe.db.get_single_value("Global Defaults", "default_company"),
				"date_of_birth": "1990-05-08",
				"date_of_joining": "2020-01-01",
				"gender": "Female",
				"department": frappe.get_all("Department", pluck="name", limit=1)[0],
				"status": "Active",
				"holiday_list": HOLIDAY_LIST,
				"one_fm_first_name_in_arabic": "اختبار",
				"one_fm_last_name_in_arabic": "اختبار",
				"one_fm_basic_salary": 100,
			}
		)
		employee.insert(ignore_permissions=True)
		# The User link is set afterwards on purpose: with user_id on the insert,
		# ERPNext saves the User as well, which rebuilds its Contact and can fall
		# over on a duplicate primary email. The reports only need the link.
		frappe.db.set_value("Employee", employee.name, "user_id", user, update_modified=False)
		return employee.name

	@classmethod
	def _make_project(cls, project_name=PROJECT, on_roadmap=True):
		"""A roadmap SCRUM project managed by the Business Analyst under test.

		Sprint.sprint_prefix is fetched from the Project, and the Business Analyst
		report takes its rows from the Project Manager — both come from here.
		"""
		values = {
			"custom_sprint_prefix": SPRINT_PREFIX,
			"project_type": SCRUM_PROJECT_TYPE,
			"is_active": "Yes",
			"custom_show_in_roadmap": "Yes" if on_roadmap else "No",
			"project_manager": cls.sm_employee,
		}

		existing = frappe.db.get_value("Project", {"project_name": project_name}, "name")
		if existing:
			frappe.db.set_value("Project", existing, values, update_modified=False)
			return existing

		project = frappe.get_doc({"doctype": "Project", "project_name": project_name, **values})
		project.insert(ignore_permissions=True)
		return project.name

	@classmethod
	def _set_velocities(cls, developer_velocity, ba_velocity):
		settings = frappe.get_single("Frappe Agile Settings")
		previous = (settings.developer_velocity, settings.ba_velocity)
		settings.developer_velocity = developer_velocity
		settings.ba_velocity = ba_velocity
		settings.save(ignore_permissions=True)
		return previous

	@classmethod
	def _set_development_team(cls, users):
		"""Put these users on the Development Team, returning the previous members.

		The developer report reports on that team, so a test developer who is not
		on it has no row at all.
		"""
		settings = frappe.get_single("Frappe Agile Settings")
		previous = [row.user for row in settings.development_team if row.user]
		settings.set("development_team", [])
		for user in users:
			settings.append("development_team", {"user": user})
		settings.save(ignore_permissions=True)
		return previous

	def _make_leave(
		self, leave_type, from_date, to_date, half_day=0, half_day_date=None, employee=None
	):
		leave = frappe.get_doc(
			{
				"doctype": "Leave Application",
				"employee": employee or self.dev_employee,
				"leave_type": leave_type,
				"from_date": from_date,
				"to_date": to_date,
				"half_day": half_day,
				"half_day_date": half_day_date,
				"resumption_date": add_days(getdate(to_date), 1),
				"status": "Approved",
			}
		)
		leave.insert(ignore_permissions=True)
		leave.submit()
		return leave

	def _make_sprint(self, period, project=None):
		sprint = frappe.get_doc(
			{
				"doctype": "Sprint",
				"sprint_prefix": SPRINT_PREFIX,
				"project": project or self.project,
				"status": "Draft",
				"start_date": period[0],
				"end_date": period[1],
				"sprint_goal": "Proration test sprint",
			}
		)
		sprint.insert(ignore_permissions=True)
		return sprint

	def _make_work_item(self, sprint, title, story_points, assignee_user=None, work_item_type="User Story"):
		return frappe.get_doc(
			{
				"doctype": "Work Item",
				"work_item_type": work_item_type,
				"title": f"{TITLE_PREFIX} {title}",
				"sprint": sprint,
				"status": "Open",
				"workflow_state": "Open",
				"story_points": story_points,
				"assignee_user": assignee_user,
			}
		).insert(ignore_permissions=True)

	@staticmethod
	def _row_for(rows, field, value):
		return next((row for row in rows if row.get(field) == value), None)

	# ------------------------------------------------------------------
	# The public-holiday half
	# ------------------------------------------------------------------

	def test_weekly_offs_are_not_working_days(self):
		"""A 7-day sprint is 5 working days for someone off on Friday and Saturday."""
		period = get_period_breakdown(self.dev_employee, *CLEAN_PERIOD)
		self.assertEqual(period["working_days"], WORKING_DAYS)

	def test_a_week_without_a_public_holiday_is_left_alone(self):
		period = get_period_breakdown(self.dev_employee, *CLEAN_PERIOD)
		self.assertEqual(period["holiday_days"], 0)
		self.assertEqual(period["leave_days"], 0.0)
		self.assertEqual(period["factor"], 1.0)

	def test_a_public_holiday_cuts_the_target(self):
		"""One holiday out of five working days: four fifths of the target."""
		period = get_period_breakdown(self.dev_employee, *PERIOD)
		self.assertEqual(period["working_days"], WORKING_DAYS)
		self.assertEqual(period["holiday_days"], 1)
		self.assertEqual(period["leave_days"], 0.0)
		self.assertEqual(flt(period["factor"], 4), 0.8)
		self.assertEqual(flt(DEV_VELOCITY * period["factor"], 1), 64.0)

	def test_periods_add_up(self):
		"""Two sprints, one with a holiday: one whole target plus four fifths."""
		working_days, holiday_days, leave_days = get_proration(
			self.dev_employee, [PERIOD, CLEAN_PERIOD]
		)
		# Working days are already net of the holiday.
		self.assertEqual(working_days, 2 * WORKING_DAYS - 1)
		self.assertEqual(holiday_days, 1)
		self.assertEqual(leave_days, 0.0)
		self.assertEqual(flt(get_target(DEV_VELOCITY, working_days), 1), 144.0)

	def test_overlapping_sprints_do_not_charge_a_day_twice(self):
		"""The defect: a BA on sprints that share a week worked it once."""
		overlapping = [PERIOD, (PERIOD[0], CLEAN_PERIOD[1])]
		working_days, _holidays, _leave = get_proration(self.dev_employee, overlapping)
		merged, _h, _l = get_proration(self.dev_employee, [(PERIOD[0], CLEAN_PERIOD[1])])

		self.assertEqual(working_days, merged)
		self.assertLess(working_days, 2 * WORKING_DAYS)

	# ------------------------------------------------------------------
	# Leave, and not charging a day twice
	# ------------------------------------------------------------------

	def test_leave_and_a_public_holiday_both_count(self):
		"""A holiday plus a day's leave: three of five working days left."""
		self._make_leave(LEAVE_TYPE, "2026-08-31", "2026-08-31")
		period = get_period_breakdown(self.dev_employee, *PERIOD)
		self.assertEqual(period["holiday_days"], 1)
		self.assertEqual(period["leave_days"], 1.0)
		self.assertEqual(flt(period["factor"], 4), 0.6)
		self.assertEqual(flt(DEV_VELOCITY * period["factor"], 1), 48.0)

	def test_half_a_day_of_leave_costs_half_a_day(self):
		self._make_leave(
			LEAVE_TYPE, "2026-08-31", "2026-08-31", half_day=1, half_day_date="2026-08-31"
		)
		period = get_period_breakdown(self.dev_employee, *PERIOD)
		self.assertEqual(period["leave_days"], 0.5)
		self.assertEqual(flt(period["factor"], 4), 0.7)

	def test_leave_on_the_public_holiday_is_not_charged_twice(self):
		"""This Leave Type counts holidays as leave; the day still costs once.

		The leave runs Thu 27 (the public holiday) to Sat 29 (both weekly offs),
		so it costs no working days of its own — the holiday is the only loss.
		"""
		self._make_leave(LEAVE_TYPE_INCL_HOLIDAY, PUBLIC_HOLIDAY, "2026-08-29")
		period = get_period_breakdown(self.dev_employee, *PERIOD)
		self.assertEqual(period["holiday_days"], 1)
		self.assertEqual(period["leave_days"], 0.0)
		self.assertEqual(flt(period["factor"], 4), 0.8)

	def test_leave_outside_the_sprint_is_ignored(self):
		"""Leave the week before the sprint does not touch this sprint's target."""
		self._make_leave(LEAVE_TYPE, "2026-08-17", "2026-08-19")
		period = get_period_breakdown(self.dev_employee, *PERIOD)
		self.assertEqual(period["leave_days"], 0.0)
		self.assertEqual(flt(period["factor"], 4), 0.8)

	def test_leave_across_the_whole_sprint_leaves_nothing(self):
		self._make_leave(LEAVE_TYPE, "2026-08-20", "2026-09-10")
		period = get_period_breakdown(self.dev_employee, *PERIOD)
		self.assertEqual(period["factor"], 0.0)

	# ------------------------------------------------------------------
	# Nothing to prorate against
	# ------------------------------------------------------------------

	def test_no_staff_record_means_no_proration(self):
		period = get_period_breakdown(None, *PERIOD)
		self.assertEqual(period["factor"], 1.0)
		self.assertEqual(period["holiday_days"], 0)
		# A whole sprint's working days, so the target comes out at the velocity
		# itself. Counting calendar days here would have inflated it by the
		# weekend now that the target is derived from days rather than a ratio.
		self.assertEqual(period["working_days"], SPRINT_WORKING_DAYS)
		self.assertEqual(get_target(DEV_VELOCITY, period["working_days"]), DEV_VELOCITY)

	# ------------------------------------------------------------------
	# End to end, through the reports themselves
	# ------------------------------------------------------------------

	def test_developer_report_prorates_the_target(self):
		sprint = self._make_sprint(PERIOD)
		self._make_work_item(sprint.name, "dev", 12, assignee_user=DEV_USER)

		columns, rows = developer_report(
			{"start_date": PERIOD[0], "end_date": PERIOD[1], "developer": DEV_USER}
		)
		fieldnames = [column["fieldname"] for column in columns]
		for fieldname in ("days", "target_points"):
			self.assertIn(fieldname, fieldnames)

		row = self._row_for(rows, "developer", frappe.db.get_value("User", DEV_USER, "full_name"))
		self.assertIsNotNone(row, f"no row for {DEV_USER} in {rows}")
		# Working / Holiday / Leave, as Production renders it.
		self.assertEqual(row["days"], "4.0 / 1 / 0.0")
		self.assertEqual(row["target_points"], 64.0)
		self.assertEqual(row["points_scoped"], 12.0)
		# 12 scoped against a 64-point target, not against 80.
		self.assertEqual(row["percentage_target"], 18.75)

	def _copy_sprint_row(self, sprint, work_item):
		"""Write a second Sprint Work Item row for *work_item*, as a repeated carry forward did."""
		row = frappe.get_all(
			"Sprint Work Item",
			filters={"parent": sprint, "work_item": work_item},
			fields=["work_item_type", "title", "status", "story_points", "assignee_user"],
		)[0]
		frappe.get_doc(
			{
				"doctype": "Sprint Work Item",
				"parent": sprint,
				"parentfield": "work_items",
				"parenttype": "Sprint",
				"work_item": work_item,
				"is_brought_forward": 1,
				**row,
			}
		).insert(ignore_permissions=True)

	def test_developer_report_counts_a_repeated_sprint_row_once(self):
		sprint = self._make_sprint(PERIOD)
		repeated = self._make_work_item(sprint.name, "repeated", 8, assignee_user=DEV_USER)
		self._make_work_item(sprint.name, "single", 4, assignee_user=DEV_USER)
		self._copy_sprint_row(sprint.name, repeated.name)
		self._copy_sprint_row(sprint.name, repeated.name)

		_columns, rows = developer_report(
			{"start_date": PERIOD[0], "end_date": PERIOD[1], "sprint": [sprint.name], "developer": DEV_USER}
		)
		row = self._row_for(rows, "developer", frappe.db.get_value("User", DEV_USER, "full_name"))
		self.assertIsNotNone(row, f"no row for {DEV_USER} in {rows}")
		# 8 + 4, not 8 + 8 + 8 + 4.
		self.assertEqual(row["points_scoped"], 12.0)
		self.assertEqual(row["spillover_points"], 12.0)
		self.assertEqual(row["work_items_assigned"], 2)

	def test_business_analyst_report_counts_a_repeated_sprint_row_once(self):
		sprint = self._make_sprint(PERIOD)
		repeated = self._make_work_item(sprint.name, "sm repeated", 10)
		self._copy_sprint_row(sprint.name, repeated.name)

		_columns, rows = business_analyst_report(
			{"start_date": PERIOD[0], "end_date": PERIOD[1], "business_analyst": self.sm_employee}
		)
		row = self._business_analyst_row(rows)
		self.assertEqual(row["points_scoped"], 10.0)

	def test_developer_report_reports_only_on_the_development_team(self):
		"""An assignee who is not on the team is not a developer."""
		sprint = self._make_sprint(PERIOD)
		self._make_work_item(sprint.name, "off team", 8, assignee_user=SM_USER)
		self._make_work_item(sprint.name, "on team", 4, assignee_user=DEV_USER)

		_columns, rows = developer_report({"start_date": PERIOD[0], "end_date": PERIOD[1]})
		names = [row["developer"] for row in rows]
		self.assertIn(frappe.db.get_value("User", DEV_USER, "full_name"), names)
		self.assertNotIn(frappe.db.get_value("User", SM_USER, "full_name"), names)

	def test_developer_report_leaves_an_unlinked_user_alone(self):
		sprint = self._make_sprint(PERIOD)
		self._make_work_item(sprint.name, "unlinked", 5, assignee_user=UNLINKED_USER)

		_columns, rows = developer_report(
			{"start_date": PERIOD[0], "end_date": PERIOD[1], "developer": UNLINKED_USER}
		)
		row = self._row_for(
			rows, "developer", frappe.db.get_value("User", UNLINKED_USER, "full_name")
		)
		self.assertIsNotNone(row, f"no row for {UNLINKED_USER} in {rows}")
		self.assertEqual(row["target_points"], DEV_VELOCITY)

	def test_business_analyst_report_prorates_the_target(self):
		sprint = self._make_sprint(PERIOD)
		self._make_work_item(sprint.name, "sm", 10)

		columns, rows = business_analyst_report(
			{"start_date": PERIOD[0], "end_date": PERIOD[1], "business_analyst": self.sm_employee}
		)
		fieldnames = [column["fieldname"] for column in columns]
		for fieldname in ("days", "expected_velocity", "new_work_items"):
			self.assertIn(fieldname, fieldnames)

		row = self._business_analyst_row(rows)
		# Net of the public holiday in the window.
		# Working / Holiday / Leave, as Production renders it.
		self.assertEqual(row["days"], "4.0 / 1 / 0.0")
		self.assertEqual(row["expected_velocity"], 80.0)  # 100 × 4/5
		self.assertEqual(row["points_scoped"], 10.0)
		self.assertEqual(row["percentage_target"], 12.5)

	def test_business_analyst_report_counts_leave_too(self):
		"""The report had no time-off accounting at all before this."""
		self._make_leave(LEAVE_TYPE, "2026-08-31", "2026-08-31", employee=self.sm_employee)

		sprint = self._make_sprint(PERIOD)
		self._make_work_item(sprint.name, "sm leave", 10)

		_columns, rows = business_analyst_report(
			{"start_date": PERIOD[0], "end_date": PERIOD[1], "business_analyst": self.sm_employee}
		)
		row = self._business_analyst_row(rows)
		self.assertEqual(row["expected_velocity"], 60.0)  # 100 × 3/5

	# ------------------------------------------------------------------
	# Which sprints and which people the Business Analyst report reports on
	# ------------------------------------------------------------------

	def test_a_sprint_overlapping_by_one_day_counts(self):
		"""One shared day is enough; the next sprint along shares none."""
		self._make_sprint(PERIOD)
		# 1 Sep is the last day of the window and the first of this sprint.
		self._make_sprint(("2026-09-01", "2026-09-07"))
		# Starts the day after the window ends.
		self._make_sprint(CLEAN_PERIOD)

		_columns, rows = business_analyst_report({"start_date": PERIOD[0], "end_date": PERIOD[1]})
		row = self._business_analyst_row(rows)
		self.assertEqual(row["no_of_sprints"], 2)
		self.assertNotIn(CLEAN_PERIOD[0], row["sprints"])

	def test_a_project_off_the_roadmap_has_no_row(self):
		off_roadmap = self._make_project(OFF_ROADMAP_PROJECT, on_roadmap=False)
		self._make_sprint(PERIOD, project=off_roadmap)

		_columns, rows = business_analyst_report({"start_date": PERIOD[0], "end_date": PERIOD[1]})
		self.assertIsNone(self._business_analyst_row(rows), f"off-roadmap project reported in {rows}")

	def test_the_project_filter_narrows_to_the_named_projects(self):
		self._make_sprint(PERIOD)

		_columns, rows = business_analyst_report(
			{
				"start_date": PERIOD[0],
				"end_date": PERIOD[1],
				"project": [self._make_project(OFF_ROADMAP_PROJECT, on_roadmap=True)],
			}
		)
		self.assertIsNone(self._business_analyst_row(rows), f"unnamed project reported in {rows}")

	def test_business_analyst_options_offer_the_project_managers(self):
		values = [option["value"] for option in business_analyst_options()]
		self.assertIn(self.sm_employee, values)
		self.assertNotIn(self.dev_employee, values)

	# ------------------------------------------------------------------
	# New Work Items - counted over the row's sprint dates, whatever the sprint
	# ------------------------------------------------------------------

	def test_new_work_items_counts_the_rows_sprint_dates_not_the_filters(self):
		"""The sprint starts before the filter does; an item created in that gap still counts."""
		sprint = self._make_sprint(PERIOD)
		early = self._make_work_item(sprint.name, "before the filter", 3)
		self._set_creator(early.name, SM_USER, f"{PERIOD[0]} 09:00:00")

		_columns, rows = business_analyst_report({"start_date": "2026-08-28", "end_date": PERIOD[1]})
		row = self._business_analyst_row(rows)
		self.assertEqual(row["sprint_start_date"], getdate(PERIOD[0]))
		self.assertEqual(row["new_work_items"], 1)

	def test_new_work_items_counts_what_the_business_analyst_created_in_range(self):
		sprint = self._make_sprint(PERIOD)
		inside = self._make_work_item(sprint.name, "inside", 3)
		outside = self._make_work_item(sprint.name, "outside", 3)
		self._set_creator(inside.name, SM_USER, f"{PERIOD[1]} 09:00:00")
		# Created by the same person, one day after the row's range ends.
		self._set_creator(outside.name, SM_USER, f"{CLEAN_PERIOD[0]} 09:00:00")

		_columns, rows = business_analyst_report({"start_date": PERIOD[0], "end_date": PERIOD[1]})
		row = self._business_analyst_row(rows)
		self.assertEqual(row["new_work_items"], 1)

	def test_new_work_items_counts_a_sprint_the_row_does_not_list(self):
		"""Created in the range, filed under a sprint outside the reported window.

		The column answers how much this person raised in the period, not where
		it was filed, so this one counts alongside the item in the listed sprint."""
		sprint = self._make_sprint(PERIOD)
		self._make_work_item(sprint.name, "counted", 3)
		elsewhere = self._make_sprint(CLEAN_PERIOD)
		theirs = self._make_work_item(elsewhere.name, "other sprint", 3)
		self._set_creator(theirs.name, SM_USER, f"{PERIOD[1]} 09:00:00")
		self._set_creator(
			frappe.db.get_value("Work Item", {"title": f"{TITLE_PREFIX} counted"}),
			SM_USER,
			f"{PERIOD[1]} 09:00:00",
		)

		_columns, rows = business_analyst_report({"start_date": PERIOD[0], "end_date": PERIOD[1]})
		row = self._business_analyst_row(rows)
		self.assertEqual(row["new_work_items"], 2)

	def test_new_work_items_ignores_another_persons_items(self):
		sprint = self._make_sprint(PERIOD)
		theirs = self._make_work_item(sprint.name, "theirs", 3)
		self._set_creator(theirs.name, DEV_USER, f"{PERIOD[1]} 09:00:00")

		_columns, rows = business_analyst_report({"start_date": PERIOD[0], "end_date": PERIOD[1]})
		row = self._business_analyst_row(rows)
		self.assertEqual(row["new_work_items"], 0)

	def test_story_points_delivered_sums_done_items_in_sprints_inside_the_row_dates(self):
		sprint = self._make_sprint(PERIOD)
		later = self._make_sprint(CLEAN_PERIOD)
		delivered = self._make_work_item(sprint.name, "delivered", 5, assignee_user=SM_USER)
		self._make_work_item(sprint.name, "not done", 3, assignee_user=SM_USER)
		outside = self._make_work_item(later.name, "later sprint", 8, assignee_user=SM_USER)
		theirs = self._make_work_item(sprint.name, "theirs done", 13, assignee_user=DEV_USER)
		for name in (delivered.name, outside.name, theirs.name):
			frappe.db.set_value("Work Item", name, {"workflow_state": "Done", "status": "Done"})

		_columns, rows = business_analyst_report({"start_date": PERIOD[0], "end_date": PERIOD[1]})
		row = self._business_analyst_row(rows)
		self.assertEqual(row["story_points_delivered"], 5.0)

	def test_developer_report_counts_work_items_created_in_the_rows_sprints(self):
		"""Created by the developer and in the row's sprint, whoever is assigned and whenever created."""
		sprint = self._make_sprint(PERIOD)
		later = self._make_sprint(CLEAN_PERIOD)
		own = self._make_work_item(sprint.name, "dev own", 3, assignee_user=DEV_USER)
		for_other = self._make_work_item(sprint.name, "dev for other", 3, assignee_user=UNLINKED_USER)
		task = self._make_work_item(sprint.name, "dev task", 1, assignee_user=DEV_USER, work_item_type="Task")
		by_other = self._make_work_item(sprint.name, "by other", 3, assignee_user=DEV_USER)
		elsewhere = self._make_work_item(later.name, "dev elsewhere", 3, assignee_user=DEV_USER)
		self._set_creator(own.name, DEV_USER, f"{CLEAN_PERIOD[1]} 09:00:00")
		for name in (for_other.name, task.name, elsewhere.name):
			self._set_creator(name, DEV_USER, f"{PERIOD[1]} 09:00:00")
		self._set_creator(by_other.name, SM_USER, f"{PERIOD[1]} 09:00:00")

		self.assertEqual(self._developer_row()["new_work_items"], 3)

	def test_developer_report_counts_stories_bugs_and_tasks_assigned(self):
		sprint = self._make_sprint(PERIOD)
		self._make_work_item(sprint.name, "dev story", 3, assignee_user=DEV_USER)
		self._make_work_item(sprint.name, "dev bug", 2, assignee_user=DEV_USER, work_item_type="Bug")
		self._make_work_item(sprint.name, "dev task", 1, assignee_user=DEV_USER, work_item_type="Task")
		self._make_work_item(sprint.name, "other story", 3, assignee_user=UNLINKED_USER)

		self.assertEqual(self._developer_row()["work_items_assigned"], 3)

	def test_developer_report_orchestrator_usage_counts_every_status(self):
		sprint = self._make_sprint(PERIOD)
		done = self._make_work_item(sprint.name, "orchestrated done", 3, assignee_user=DEV_USER)
		self._make_work_item(sprint.name, "orchestrated open", 3, assignee_user=DEV_USER)
		self._make_work_item(sprint.name, "manual one", 3, assignee_user=DEV_USER)
		self._make_work_item(sprint.name, "manual two", 3, assignee_user=DEV_USER)
		frappe.db.set_value(
			"Work Item", {"title": ("like", f"{TITLE_PREFIX} orchestrated%")}, "orchestrator", 1
		)
		frappe.db.set_value("Sprint Work Item", {"work_item": done.name}, "status", "Done")

		self.assertEqual(self._developer_row()["orchestrator_usage"], 50.0)

	def test_developer_report_counts_done_orchestrator_stories(self):
		sprint = self._make_sprint(PERIOD)
		done = self._make_work_item(sprint.name, "orchestrated done", 3, assignee_user=DEV_USER)
		self._make_work_item(sprint.name, "orchestrated open", 3, assignee_user=DEV_USER)
		frappe.db.set_value(
			"Work Item", {"title": ("like", f"{TITLE_PREFIX} orchestrated%")}, "orchestrator", 1
		)
		frappe.db.set_value("Sprint Work Item", {"work_item": done.name}, "status", "Done")

		_columns, rows = developer_report(
			{"start_date": PERIOD[0], "end_date": PERIOD[1], "developer": DEV_USER}
		)
		row = self._row_for(rows, "developer", frappe.db.get_value("User", DEV_USER, "full_name"))
		self.assertEqual(row["orchestrator_stories"], 1)

	def _developer_row(self):
		_columns, rows = developer_report(
			{"start_date": PERIOD[0], "end_date": PERIOD[1], "developer": DEV_USER}
		)
		return self._row_for(rows, "developer", frappe.db.get_value("User", DEV_USER, "full_name"))

	def _business_analyst_row(self, rows):
		full_name = frappe.db.get_value("Employee", self.sm_employee, "employee_name")
		return self._row_for(rows, "business_analyst", full_name)

	@staticmethod
	def _set_creator(work_item, user, created_at):
		"""Who created a work item and when — the report reads owner and creation."""
		frappe.db.set_value(
			"Work Item", work_item, {"owner": user, "creation": created_at}, update_modified=False
		)


class TestProrationHelpers(FrappeTestCase):
	"""`as_list` and `merge_periods` are pure functions: no fixtures, no database."""

	# ------------------------------------------------------------------
	# as_list
	# ------------------------------------------------------------------

	def test_empty_string_is_an_empty_list(self):
		self.assertEqual(as_list(""), [])

	def test_none_is_an_empty_list(self):
		self.assertEqual(as_list(None), [])

	def test_a_json_array_string_is_parsed_into_names(self):
		self.assertEqual(
			as_list('["HR-EMP-001","HR-EMP-002"]'), ["HR-EMP-001", "HR-EMP-002"]
		)

	def test_a_bare_name_that_is_not_json_stays_a_single_item_list(self):
		self.assertEqual(as_list("HR-EMP-001"), ["HR-EMP-001"])

	def test_empty_entries_in_a_list_are_dropped(self):
		self.assertEqual(as_list(["HR-EMP-001", "", None]), ["HR-EMP-001"])

	# ------------------------------------------------------------------
	# merge_periods
	# ------------------------------------------------------------------

	def test_overlapping_windows_merge_into_one_range(self):
		periods = [("2026-08-01", "2026-08-10"), ("2026-08-05", "2026-08-15")]
		self.assertEqual(
			merge_periods(periods),
			[(getdate("2026-08-01"), getdate("2026-08-15"))],
		)

	def test_windows_a_single_day_apart_are_merged(self):
		periods = [("2026-08-01", "2026-08-10"), ("2026-08-11", "2026-08-20")]
		self.assertEqual(
			merge_periods(periods),
			[(getdate("2026-08-01"), getdate("2026-08-20"))],
		)

	def test_windows_a_week_apart_stay_separate(self):
		periods = [("2026-08-01", "2026-08-10"), ("2026-08-18", "2026-08-25")]
		self.assertEqual(
			merge_periods(periods),
			[
				(getdate("2026-08-01"), getdate("2026-08-10")),
				(getdate("2026-08-18"), getdate("2026-08-25")),
			],
		)

	def test_a_window_ending_before_it_starts_is_dropped(self):
		periods = [("2026-08-10", "2026-08-01"), ("2026-08-15", "2026-08-20")]
		self.assertEqual(
			merge_periods(periods),
			[(getdate("2026-08-15"), getdate("2026-08-20"))],
		)
