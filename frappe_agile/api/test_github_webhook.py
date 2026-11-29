# Copyright (c) 2026, One FM and contributors
# For license information, please see license.txt
"""
Unit tests for frappe_agile.api.github_webhook

Run with:
	bench --site onefm run-tests --app frappe_agile \
		--module frappe_agile.api.test_github_webhook
"""

import hashlib
import hmac
import json
import unittest
from unittest.mock import MagicMock, patch

import frappe


# ---------------------------------------------------------------------------
# Helpers
# ---------------------------------------------------------------------------

def _make_signature(secret: str, body: bytes) -> str:
	sig = hmac.new(
		key=secret.encode("utf-8"),
		msg=body,
		digestmod=hashlib.sha256,
	).hexdigest()
	return f"sha256={sig}"


def _build_pr_payload(
	action: str,
	merged: bool = False,
	body: str = "",
	title: str = "",
	branch: str = "feature/some-branch",
	pr_url: str = "https://github.com/org/repo/pull/1",
	requested_reviewers: list[dict] | None = None,
) -> dict:
	return {
		"action": action,
		"pull_request": {
			"html_url": pr_url,
			"merged": merged,
			"body": body,
			"title": title,
			"head": {"ref": branch},
			"requested_reviewers": requested_reviewers or [],
		},
	}


def _build_review_payload(
	state: str,
	body: str = "",
	title: str = "",
	branch: str = "feature/some-branch",
) -> dict:
	return {
		"review": {"state": state},
		"pull_request": {
			"html_url": "https://github.com/org/repo/pull/2",
			"body": body,
			"title": title,
			"head": {"ref": branch},
		},
	}


def _build_push_payload(
	ref: str = "refs/heads/feature/WI-000001-my-task",
	commit_messages: list[str] | None = None,
) -> dict:
	return {
		"ref": ref,
		"commits": [{"message": m} for m in (commit_messages or [])],
	}


# ---------------------------------------------------------------------------
# Test cases
# ---------------------------------------------------------------------------


class TestGetWebhookSecret(unittest.TestCase):
	"""Tests for _get_webhook_secret() lookup priority."""

	def _mod(self):
		from frappe_agile.api import github_webhook
		return github_webhook

	@patch("frappe.conf")
	@patch("frappe_agile.api.github_webhook.get_decrypted_password", return_value="settings-secret")
	def test_settings_secret_takes_priority(self, _mock_decrypt, _mock_conf):
		"""When both Settings and conf have a secret, Settings wins."""
		_mock_conf.get.return_value = "conf-secret"
		result = self._mod()._get_webhook_secret()
		self.assertEqual(result, "settings-secret")

	@patch("frappe.conf")
	@patch("frappe_agile.api.github_webhook.get_decrypted_password", return_value="settings-secret")
	def test_settings_secret_only(self, _mock_decrypt, _mock_conf):
		"""When only Settings has a secret, it should be returned."""
		_mock_conf.get.return_value = None
		result = self._mod()._get_webhook_secret()
		self.assertEqual(result, "settings-secret")

	@patch("frappe.conf")
	@patch("frappe_agile.api.github_webhook.get_decrypted_password", return_value=None)
	def test_conf_fallback(self, _mock_decrypt, _mock_conf):
		"""When Settings is empty, should fall back to frappe.conf."""
		_mock_conf.get.return_value = "conf-secret"
		result = self._mod()._get_webhook_secret()
		self.assertEqual(result, "conf-secret")

	@patch("frappe.conf")
	@patch("frappe_agile.api.github_webhook.get_decrypted_password", return_value=None)
	def test_returns_none_when_not_configured(self, _mock_decrypt, _mock_conf):
		"""When neither source has a secret, return None."""
		_mock_conf.get.return_value = None
		result = self._mod()._get_webhook_secret()
		self.assertIsNone(result)


class TestGithubWebhookSignature(unittest.TestCase):
	"""HMAC signature verification tests."""

	def _mod(self):
		from frappe_agile.api import github_webhook
		return github_webhook

	def test_valid_signature_passes(self):
		"""A correctly-signed payload should not raise."""
		mod = self._mod()
		payload_bytes = b'{"action":"ping"}'
		sig = _make_signature("test-secret", payload_bytes)

		mock_request = MagicMock()
		mock_request.headers = {"X-Hub-Signature-256": sig}
		mock_request.data = payload_bytes

		with patch("frappe.request", mock_request):
			with patch("frappe_agile.api.github_webhook._get_webhook_secret", return_value="test-secret"):
				# Should not raise
				mod._verify_signature()

	def test_missing_signature_raises(self):
		"""Missing header should raise AuthenticationError."""
		mod = self._mod()
		mock_request = MagicMock()
		mock_request.headers = {}
		mock_request.data = b"{}"

		with patch("frappe.request", mock_request):
			with patch("frappe_agile.api.github_webhook._get_webhook_secret", return_value="test-secret"):
				with self.assertRaises(frappe.exceptions.AuthenticationError):
					mod._verify_signature()

	def test_wrong_signature_raises(self):
		"""A tampered payload should raise AuthenticationError."""
		mod = self._mod()
		payload_bytes = b'{"action":"ping"}'
		bad_sig = "sha256=deadbeef"

		mock_request = MagicMock()
		mock_request.headers = {"X-Hub-Signature-256": bad_sig}
		mock_request.data = payload_bytes

		with patch("frappe.request", mock_request):
			with patch("frappe_agile.api.github_webhook._get_webhook_secret", return_value="test-secret"):
				with self.assertRaises(frappe.exceptions.AuthenticationError):
					mod._verify_signature()

	def test_no_secret_configured_raises(self):
		"""When no secret is configured anywhere, should raise AuthenticationError."""
		mod = self._mod()
		mock_request = MagicMock()
		mock_request.headers = {"X-Hub-Signature-256": "sha256=abc"}
		mock_request.data = b"{}"

		with patch("frappe.request", mock_request):
			with patch("frappe_agile.api.github_webhook._get_webhook_secret", return_value=None):
				with self.assertRaises(frappe.exceptions.AuthenticationError):
					mod._verify_signature()


class TestExtractWiName(unittest.TestCase):
	"""WI name extraction from free text."""

	def _mod(self):
		from frappe_agile.api import github_webhook
		return github_webhook

	def test_extract_from_body(self):
		result = self._mod()._extract_wi_name("Closes WI-000042 as discussed", "", "")
		self.assertEqual(result, "WI-000042")

	def test_extract_from_title(self):
		result = self._mod()._extract_wi_name("", "[WI-7] fix login bug", "")
		self.assertEqual(result, "WI-7")

	def test_extract_from_branch(self):
		result = self._mod()._extract_wi_name("", "", "feature/WI-000001-add-login")
		self.assertEqual(result, "WI-000001")

	def test_priority_body_over_branch(self):
		result = self._mod()._extract_wi_name("WI-000099 in body", "", "WI-000001-branch")
		self.assertEqual(result, "WI-000099")

	def test_returns_none_when_not_found(self):
		result = self._mod()._extract_wi_name("no match here", "also nothing", "fix-typo")
		self.assertIsNone(result)

	def test_case_insensitive(self):
		result = self._mod()._extract_wi_name("wi-000042", "", "")
		self.assertEqual(result, "WI-000042")


class TestDeriveMessageName(unittest.TestCase):
	"""_derive_message_name() maps a GitHub event to a BPMN message name."""

	def _derive(self, event_type, payload):
		from frappe_agile.api import github_webhook
		return github_webhook._derive_message_name(event_type, payload)

	def test_pull_request_merged(self):
		payload = _build_pr_payload(action="closed", merged=True)
		self.assertEqual(self._derive("pull_request", payload), "github:pull_request:merged")

	def test_pull_request_closed_not_merged(self):
		payload = _build_pr_payload(action="closed", merged=False)
		self.assertEqual(self._derive("pull_request", payload), "github:pull_request:closed")

	def test_pull_request_opened(self):
		payload = _build_pr_payload(action="opened")
		self.assertEqual(self._derive("pull_request", payload), "github:pull_request:opened")

	def test_pull_request_review_approved(self):
		payload = _build_review_payload(state="APPROVED")
		self.assertEqual(
			self._derive("pull_request_review", payload), "github:pull_request_review:approved"
		)

	def test_push(self):
		payload = _build_push_payload()
		self.assertEqual(self._derive("push", payload), "github:push")

	def test_ping_returns_none(self):
		self.assertIsNone(self._derive("ping", {"zen": "Keep it logically awesome."}))


if __name__ == "__main__":
	unittest.main()
