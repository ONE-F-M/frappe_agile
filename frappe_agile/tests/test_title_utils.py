"""shorten_title keeps short titles, cuts long ones with an ellipsis, and accepts empty input."""

from frappe.tests.utils import FrappeTestCase

from frappe_agile.api.title_utils import shorten_title


class TestShortenTitle(FrappeTestCase):
	def test_title_at_limit_is_unchanged(self):
		title = "a" * 60
		self.assertEqual(shorten_title(title), title)

	def test_short_title_is_unchanged(self):
		self.assertEqual(shorten_title("Fix login bug"), "Fix login bug")

	def test_title_over_limit_is_cut_to_limit_minus_three_with_ellipsis(self):
		result = shorten_title("b" * 61)
		self.assertEqual(result, "b" * 57 + "...")
		self.assertEqual(len(result), 60)

	def test_trailing_spaces_before_ellipsis_are_removed(self):
		title = "a" * 50 + " " * 20 + "bbb"
		self.assertEqual(shorten_title(title), "a" * 50 + "...")

	def test_custom_limit_is_honoured(self):
		self.assertEqual(shorten_title("abcdefghijklmno", limit=10), "abcdefg...")

	def test_none_returns_empty_string(self):
		self.assertEqual(shorten_title(None), "")

	def test_empty_string_returns_empty_string(self):
		self.assertEqual(shorten_title(""), "")
