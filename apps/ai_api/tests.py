import json
from io import BytesIO
from unittest.mock import patch
from urllib.error import HTTPError

from django.contrib.auth import get_user_model
from django.test import TestCase, override_settings
from django.urls import reverse
from django.utils import timezone

from apps.accounts.models import Account, AccountAccess
from apps.ai_api.engine import AiError, _openai_post, answer
from apps.ai_api.models import AiAccessToken, AiDailyUsage, AiPreference
from apps.ai_api.tools import execute_tool
from apps.notifications.models import Notification
from apps.transactions.models import Transaction
from apps.workspaces.models import Membership, Workspace


@override_settings(OPENAI_MODEL="test-model", AI_DAILY_TOKEN_LIMIT=2000)
class AiAssistantTests(TestCase):
    def setUp(self):
        users = get_user_model().objects
        self.owner = users.create_user(email="owner@example.com", password="password")
        self.member = users.create_user(email="member@example.com", password="password")
        self.workspace = Workspace.objects.create(name="Shared", created_by=self.owner)
        Membership.objects.create(workspace=self.workspace, user=self.owner, role=Membership.Role.OWNER)
        self.membership = Membership.objects.create(
            workspace=self.workspace, user=self.member, role=Membership.Role.MEMBER
        )
        self.account = Account.objects.create(
            workspace=self.workspace, created_by=self.owner, name="Private account",
            account_type="bank", currency="USD", opening_balance="123.00",
        )
        self.client.force_login(self.member)

    @staticmethod
    def text_response(text="An answer", total=600):
        return {
            "status": "completed", "usage": {"total_tokens": total},
            "output": [{"type": "message", "content": [{"type": "output_text", "text": text}]}],
        }

    def test_financial_tools_are_opt_in_and_respect_account_grants(self):
        calls = []

        def fake_provider(path, payload, api_key):
            calls.append((path, payload.copy()))
            self.assertEqual(api_key, "test-key")
            if path == "responses/input_tokens":
                return {"input_tokens": 400}
            return self.text_response()

        with patch("apps.ai_api.engine._openai_post", side_effect=fake_provider):
            self.assertEqual(answer(self.member, self.workspace.pk, "Hello", api_key="test-key"), "An answer")
        names = {tool["name"] for tool in calls[0][1]["tools"]}
        self.assertNotIn("get_user_balance", names)
        self.assertFalse(calls[1][1]["store"])
        self.assertEqual(execute_tool(
            "get_user_balance", "{}", user=self.member,
            workspace_id=self.workspace.pk, financial_enabled=True,
        )["accounts"], [])
        AccountAccess.objects.create(account=self.account, membership=self.membership)
        result = execute_tool(
            "get_user_balance", "{}", user=self.member,
            workspace_id=self.workspace.pk, financial_enabled=True,
        )
        self.assertEqual(result["accounts"][0]["balance"], "123.00")
        self.assertNotIn("Private account", json.dumps(result))
        denied = execute_tool(
            "get_user_balance", "{}", user=self.member,
            workspace_id=Workspace.objects.create(name="Other", created_by=self.owner).pk,
            financial_enabled=True,
        )
        self.assertIn("error", denied)

    def test_opted_in_tool_call_sends_only_permitted_data_and_counts_both_calls(self):
        AiPreference.objects.create(user=self.member, financial_data_enabled=True)
        AccountAccess.objects.create(account=self.account, membership=self.membership)
        payloads = []
        call = {
            "status": "completed", "usage": {"total_tokens": 600},
            "output": [{"type": "function_call", "name": "get_user_balance", "arguments": "{}", "call_id": "call_1"}],
        }
        responses = iter([call, self.text_response("Balance explained")])

        def fake_provider(path, payload, api_key):
            payloads.append((path, json.loads(json.dumps(payload))))
            return {"input_tokens": 400} if path == "responses/input_tokens" else next(responses)

        with patch("apps.ai_api.engine._openai_post", side_effect=fake_provider):
            self.assertEqual(answer(self.member, self.workspace.pk, "Check my balance", api_key="test-key"), "Balance explained")
        follow_up = payloads[2][1]["input"][-1]
        self.assertIn("123.00", follow_up["output"])
        self.assertNotIn("Private account", follow_up["output"])
        self.assertEqual(AiDailyUsage.objects.get(user=self.member).tokens, 1200)

    def test_transactions_and_spending_exclude_unshared_accounts_and_descriptions(self):
        private_transaction = Transaction.objects.create(
            account=self.account, kind=Transaction.Kind.EXPENSE,
            amount="20.00", description="Private description",
        )
        member_account = Account.objects.create(
            workspace=self.workspace, created_by=self.member, name="Visible account",
            account_type="bank", currency="USD",
        )
        Transaction.objects.create(
            account=member_account, kind=Transaction.Kind.EXPENSE,
            amount="7.00", description="Visible description",
        )
        recent = execute_tool(
            "get_transactions", "{}", user=self.member,
            workspace_id=self.workspace.pk, financial_enabled=True,
        )
        self.assertEqual(len(recent["transactions"]), 1)
        self.assertEqual(recent["transactions"][0]["amount"], "7.00")
        self.assertNotIn("description", json.dumps(recent).lower())
        self.assertNotIn(str(private_transaction.pk), json.dumps(recent))
        spending = execute_tool(
            "analyse_spending", "{}", user=self.member,
            workspace_id=self.workspace.pk, financial_enabled=True,
        )
        self.assertEqual(spending["categories"], {"Other expense": "7.00"})

    def test_revoked_consent_stops_financial_followup(self):
        preference = AiPreference.objects.create(user=self.member, financial_data_enabled=True)

        def fake_provider(path, payload, api_key):
            if path == "responses/input_tokens":
                return {"input_tokens": 400}
            preference.financial_data_enabled = False
            preference.save(update_fields=["financial_data_enabled"])
            return {
                "status": "completed", "usage": {"total_tokens": 600},
                "output": [{"type": "function_call", "name": "get_user_balance", "arguments": "{}", "call_id": "call_1"}],
            }

        with patch("apps.ai_api.engine._openai_post", side_effect=fake_provider) as provider:
            with self.assertRaisesMessage(AiError, "turned off"):
                answer(self.member, self.workspace.pk, "Check my balance", api_key="test-key")
        self.assertEqual(provider.call_count, 2)

    def test_quota_is_reserved_and_unavailable_response_never_appears_successful(self):
        AiDailyUsage.objects.create(user=self.member, day=timezone.now().date(), tokens=1200)
        with patch("apps.ai_api.engine._openai_post", return_value={"input_tokens": 400}) as provider:
            with self.assertRaises(AiError) as error:
                answer(self.member, self.workspace.pk, "Question", api_key="test-key")
        self.assertEqual(error.exception.status, 429)
        self.assertEqual(provider.call_count, 1)
        self.assertEqual(AiDailyUsage.objects.get(user=self.member).tokens, 1200)
        AiDailyUsage.objects.filter(user=self.member).update(tokens=800)
        with patch("apps.ai_api.engine._openai_post", side_effect=[
            {"input_tokens": 400}, AiError("Provider unavailable"),
        ]):
            with self.assertRaisesMessage(AiError, "Provider unavailable"):
                answer(self.member, self.workspace.pk, "Question", api_key="test-key")
        self.assertEqual(AiDailyUsage.objects.get(user=self.member).tokens, 1700)
        self.assertTrue(Notification.objects.filter(user=self.member, event=Notification.Event.AI_USAGE_LIMIT).exists())

    def test_token_issue_revoke_and_workspace_authorization(self):
        page = self.client.post(reverse("ai_api:settings"), {"action": "generate-token"})
        token = page.context["new_token"]
        self.assertNotEqual(AiAccessToken.objects.get(user=self.member).token_hash, token)
        url = reverse("ai_api:ask_api")
        body = json.dumps({"workspace_id": str(self.workspace.pk), "question": "Hello"})
        with patch("apps.ai_api.views.answer", return_value="OK") as ai:
            response = self.client.post(url, body, content_type="application/json", HTTP_AUTHORIZATION=f"Bearer {token}", HTTP_X_OPENAI_API_KEY="test-key")
            self.assertEqual(response.json(), {"answer": "OK"})
            self.assertEqual(ai.call_args.kwargs["api_key"], "test-key")
            other = Workspace.objects.create(name="Other", created_by=self.owner)
            denied = self.client.post(
                url, json.dumps({"workspace_id": str(other.pk), "question": "Hello"}),
                content_type="application/json", HTTP_AUTHORIZATION=f"Bearer {token}",
            )
            self.assertEqual(denied.status_code, 403)
            self.assertEqual(ai.call_count, 1)
        self.client.post(reverse("ai_api:settings"), {"action": "revoke-token"})
        self.assertEqual(self.client.post(
            url, body, content_type="application/json", HTTP_AUTHORIZATION=f"Bearer {token}"
        ).status_code, 401)
        self.assertEqual(self.client.post(url, body, content_type="application/json").status_code, 401)

    def test_calculations_and_unconfigured_sources(self):
        loan = execute_tool(
            "calculate_loan", '{"principal":"1200","annual_rate_percent":"0","months":12}',
            user=self.member, workspace_id=self.workspace.pk, financial_enabled=False,
        )
        self.assertEqual(loan["monthly_payment"], "100.00")
        savings = execute_tool(
            "create_savings_plan", '{"target":"1","current":"0","months":3}',
            user=self.member, workspace_id=self.workspace.pk, financial_enabled=False,
        )
        self.assertEqual(savings["monthly_contribution"], "0.34")
        unavailable = execute_tool(
            "get_stock_price", "{}", user=self.member,
            workspace_id=self.workspace.pk, financial_enabled=False,
        )
        self.assertFalse(unavailable["available"])
        invalid = execute_tool(
            "calculate_loan", '{"principal":"1200","annual_rate_percent":"1e-100","months":12}',
            user=self.member, workspace_id=self.workspace.pk, financial_enabled=False,
        )
        self.assertIn("error", invalid)

    def test_provider_request_uses_request_credentials_and_json(self):
        response = BytesIO(b'{"input_tokens": 42}')
        with patch("apps.ai_api.engine.urlopen", return_value=response) as urlopen:
            result = _openai_post("responses/input_tokens", {"model": "test-model", "input": "hello"}, "test-key")
        self.assertEqual(result["input_tokens"], 42)
        request = urlopen.call_args.args[0]
        self.assertEqual(request.full_url, "https://api.openai.com/v1/responses/input_tokens")
        self.assertEqual(request.get_header("Authorization"), "Bearer test-key")
        self.assertEqual(json.loads(request.data), {"model": "test-model", "input": "hello"})

    def test_user_key_is_required_each_time_and_not_rendered_or_saved(self):
        url = reverse("ai_api:assistant")
        with patch("apps.ai_api.engine._openai_post") as provider:
            response = self.client.post(url, {"question": "Hello"})
            self.assertContains(response, "Enter a valid OpenAI API key")
            provider.assert_not_called()
        with patch("apps.ai_api.engine._openai_post", side_effect=[
            {"input_tokens": 400}, self.text_response(),
        ]) as provider:
            response = self.client.post(url, {"question": "Hello", "openai_api_key": "user-one-test-key"})
        self.assertContains(response, "An answer")
        self.assertNotContains(response, "user-one-test-key")
        self.assertEqual(provider.call_args_list[0].args[2], "user-one-test-key")
        self.assertNotIn("user-one-test-key", json.dumps(dict(self.client.session)))
        with patch("apps.ai_api.engine._openai_post") as provider:
            response = self.client.post(url, {"question": "Hello", "openai_api_key": "bad\nkey"})
            self.assertContains(response, "Enter a valid OpenAI API key")
            provider.assert_not_called()

    def test_api_requires_separate_openai_key_header(self):
        page = self.client.post(reverse("ai_api:settings"), {"action": "generate-token"})
        token = page.context["new_token"]
        body = json.dumps({"workspace_id": str(self.workspace.pk), "question": "Hello"})
        url = reverse("ai_api:ask_api")
        with patch("apps.ai_api.engine._openai_post") as provider:
            response = self.client.post(
                url, body, content_type="application/json", HTTP_AUTHORIZATION=f"Bearer {token}"
            )
        self.assertEqual(response.status_code, 400)
        provider.assert_not_called()
        with patch("apps.ai_api.engine._openai_post", side_effect=[
            {"input_tokens": 400}, self.text_response("OK"),
        ]) as provider:
            response = self.client.post(
                url, body, content_type="application/json",
                HTTP_AUTHORIZATION=f"Bearer {token}", HTTP_X_OPENAI_API_KEY="user-two-test-key",
            )
        self.assertEqual(response.json(), {"answer": "OK"})
        self.assertEqual(provider.call_args_list[0].args[2], "user-two-test-key")

    def test_provider_key_failure_is_explicit_and_does_not_expose_key(self):
        error = HTTPError("https://api.openai.com/v1/responses", 401, "Unauthorized", {}, None)
        with patch("apps.ai_api.engine.urlopen", side_effect=error):
            with self.assertRaises(AiError) as raised:
                _openai_post("responses", {}, "user-test-key")
        self.assertIn("rejected the API key", str(raised.exception))
        self.assertNotIn("user-test-key", str(raised.exception))
