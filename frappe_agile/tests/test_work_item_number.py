# Copyright (c) 2026, One FM and contributors
# For license information, please see license.txt

from frappe.tests.utils import FrappeTestCase

from frappe_agile.api.work_item_number import work_item_number


class TestWorkItemNumber(FrappeTestCase):
	def test_returns_number_after_prefix(self):
		self.assertEqual(work_item_number("WI-000123"), 123)

	def test_rejects_name_without_wi_prefix(self):
		with self.assertRaises(ValueError):
			work_item_number("ABC")
