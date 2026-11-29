from datetime import timedelta

from django.contrib.auth import get_user_model
from django.test import TestCase
from django.utils import timezone

from apps.accounts.models import Account, AccountAccess
from apps.notifications.forms import NotificationRuleForm
from apps.notifications.models import (
    Notification,
    NotificationPreference,
    NotificationRule,
)
from apps.notifications.services import create_notification
from apps.notifications.tasks import publish_due_notifications
from apps.transactions.models import Transaction
from apps.workspaces.models import Membership, Workspace


class NotificationTests(TestCase):
    def setUp(self):
        self.user = get_user_model().objects.create_user(
            email="notifications@example.com",
            password="Strong-password-493!",
        )
        self.workspace = Workspace.objects.create(
            name="Notification workspace",
            created_by=self.user,
            workspace_type=Workspace.WorkspaceType.PERSONAL,
        )
        self.membership = Membership.objects.create(
            workspace=self.workspace,
            user=self.user,
            role=Membership.Role.OWNER,
        )
        self.account = Account.objects.create(
            workspace=self.workspace,
            name="Cash Wallet",
            account_type=Account.AccountType.CASH,
            currency=self.workspace.base_currency,
            opening_balance="500.00",
        )
        self.client.force_login(self.user)

    def test_posted_transaction_creates_deduplicated_in_app_notification(self):
        transaction = Transaction.objects.create(
            account=self.account,
            kind=Transaction.Kind.EXPENSE,
            amount="45.00",
            description="Lunch",
        )

        notification = Notification.objects.get(user=self.user)
        self.assertEqual(notification.transaction, transaction)
        self.assertEqual(notification.category, Notification.Category.TRANSACTIONS)
        self.assertEqual(notification.event, Notification.Event.EXPENSE_RECORDED)
        self.assertEqual(notification.message, "Your USD 45.00 expense was recorded.")
        self.assertIsNone(notification.read_at)

        response = self.client.get("/notifications/")
        self.assertEqual(response.status_code, 200)
        self.assertContains(response, "Your USD 45.00 expense was recorded.")
        self.assertContains(response, "1 unread notification")
        self.assertContains(self.client.get("/"), 'class="notification-badge"')

        response = self.client.post(f"/notifications/{notification.pk}/read/")
        self.assertEqual(response.status_code, 302)
        notification.refresh_from_db()
        self.assertIsNotNone(notification.read_at)

    def test_transaction_notification_respects_category_preferences(self):
        NotificationPreference.objects.create(
            user=self.user,
            category=Notification.Category.TRANSACTIONS,
            enabled=False,
        )

        Transaction.objects.create(
            account=self.account,
            kind=Transaction.Kind.INCOME,
            amount="100.00",
        )

        self.assertFalse(Notification.objects.filter(user=self.user).exists())

    def test_transaction_notifications_only_go_to_members_with_account_access(self):
        member = get_user_model().objects.create_user(
            email="private-notification@example.com",
            password="Strong-password-493!",
        )
        member_membership = Membership.objects.create(
            workspace=self.workspace,
            user=member,
            role=Membership.Role.MEMBER,
        )
        self.client.force_login(member)

        Transaction.objects.create(
            account=self.account,
            kind=Transaction.Kind.EXPENSE,
            amount="10.00",
            description="Private expense",
        )

        self.assertFalse(Notification.objects.filter(user=member).exists())

        AccountAccess.objects.create(
            account=self.account,
            membership=member_membership,
            can_write=False,
        )
        Transaction.objects.create(
            account=self.account,
            kind=Transaction.Kind.EXPENSE,
            amount="12.00",
            description="Shared expense",
        )
        notification = Notification.objects.get(user=member)
        self.assertEqual(notification.account, self.account)
        self.assertEqual(notification.transaction.description, "Shared expense")
        self.assertContains(
            self.client.get("/notifications/"),
            "Your USD 12.00 expense was recorded.",
        )

    def test_low_balance_rule_fires_when_account_crosses_threshold(self):
        NotificationRule.objects.create(
            user=self.user,
            workspace=self.workspace,
            account=self.account,
            kind=NotificationRule.Kind.LOW_BALANCE,
            threshold="200.00",
        )

        Transaction.objects.create(
            account=self.account,
            kind=Transaction.Kind.EXPENSE,
            amount="350.00",
        )

        alert = Notification.objects.get(
            user=self.user,
            event=Notification.Event.LOW_BALANCE,
        )
        self.assertEqual(alert.priority, Notification.Priority.HIGH)
        self.assertEqual(alert.account, self.account)

    def test_large_transaction_rule_and_rule_form_respect_account_grants(self):
        NotificationRule.objects.create(
            user=self.user,
            workspace=self.workspace,
            kind=NotificationRule.Kind.LARGE_TRANSACTION,
            threshold="100.00",
        )
        Transaction.objects.create(
            account=self.account,
            kind=Transaction.Kind.EXPENSE,
            amount="120.00",
        )
        self.assertTrue(
            Notification.objects.filter(
                user=self.user,
                event=Notification.Event.LARGE_TRANSACTION,
                priority=Notification.Priority.HIGH,
            ).exists()
        )

        member = get_user_model().objects.create_user(
            email="rule-member@example.com",
            password="Strong-password-493!",
        )
        Membership.objects.create(
            workspace=self.workspace,
            user=member,
            role=Membership.Role.MEMBER,
        )
        self.client.force_login(member)

        response = self.client.post(
            "/notifications/preferences/",
            {
                "action": "save_rule",
                "kind": NotificationRule.Kind.LOW_BALANCE,
                "account": str(self.account.pk),
                "threshold": "50",
            },
        )

        self.assertEqual(response.status_code, 200)
        self.assertContains(response, "Select a valid choice")
        self.assertFalse(NotificationRule.objects.filter(user=member).exists())

    def test_threshold_label_matches_alert_rule_kind(self):
        accounts = Account.objects.filter(workspace=self.workspace)

        low_balance = NotificationRuleForm(
            data={"kind": NotificationRule.Kind.LOW_BALANCE},
            accounts=accounts,
        )
        large_transaction = NotificationRuleForm(
            data={"kind": NotificationRule.Kind.LARGE_TRANSACTION},
            accounts=accounts,
        )

        self.assertEqual(
            low_balance.fields["threshold"].label,
            "Alert when balance is at or below",
        )
        self.assertEqual(
            large_transaction.fields["threshold"].label,
            "Alert when transaction is at or above",
        )

    def test_preferences_can_disable_categories_and_persist_choices(self):
        response = self.client.post(
            "/notifications/preferences/",
            {
                "action": "save_preferences",
                "categories": [
                    Notification.Category.FINANCIAL,
                    Notification.Category.GOALS,
                ],
            },
        )

        self.assertEqual(response.status_code, 302)
        self.assertTrue(
            NotificationPreference.objects.get(
                user=self.user,
                category=Notification.Category.FINANCIAL,
            ).enabled
        )
        self.assertFalse(
            NotificationPreference.objects.get(
                user=self.user,
                category=Notification.Category.TRANSACTIONS,
            ).enabled
        )

    def test_category_preferences_can_be_saved_without_a_workspace(self):
        self.membership.delete()

        response = self.client.post(
            "/notifications/preferences/",
            {
                "action": "save_preferences",
                "categories": [Notification.Category.SYSTEM],
            },
        )

        self.assertEqual(response.status_code, 302)
        self.assertTrue(
            NotificationPreference.objects.get(
                user=self.user,
                category=Notification.Category.SYSTEM,
            ).enabled
        )
        self.assertFalse(
            NotificationPreference.objects.get(
                user=self.user,
                category=Notification.Category.TRANSACTIONS,
            ).enabled
        )

    def test_goal_progress_creates_notifications_at_crossed_milestones(self):
        from apps.dashboard.models import Goal

        goal = Goal.objects.create(
            workspace=self.workspace,
            created_by=self.user,
            name="Rainy day fund",
            category=Goal.Category.EMERGENCY,
            target_amount="1000.00",
        )

        response = self.client.post(
            "/goals/",
            {
                "action": "progress",
                "goal_id": goal.pk,
                "current_savings": "800.00",
            },
        )

        self.assertEqual(response.status_code, 302)
        self.assertEqual(
            set(
                Notification.objects.filter(user=self.user).values_list(
                    "event", flat=True
                )
            ),
            {
                Notification.Event.GOAL_25,
                Notification.Event.GOAL_50,
                Notification.Event.GOAL_75,
            },
        )

    def test_scheduled_in_app_notification_is_published_when_due(self):
        notification = create_notification(
            user=self.user,
            workspace=self.workspace,
            category=Notification.Category.REMINDERS,
            event=Notification.Event.RENT_DUE,
            title="Rent due",
            message="Rent is due tomorrow.",
            scheduled_for=timezone.now() + timedelta(days=1),
            deduplication_key="scheduled-rent-reminder",
        )
        self.assertIsNone(notification.delivered_at)
        self.assertFalse(
            self.client.get("/notifications/").context["groups"]
        )

        Notification.objects.filter(pk=notification.pk).update(
            scheduled_for=timezone.now() - timedelta(seconds=1)
        )
        self.assertEqual(publish_due_notifications(), 1)
        notification.refresh_from_db()
        self.assertIsNotNone(notification.delivered_at)
        self.assertContains(self.client.get("/notifications/"), "Rent due")

    def test_read_all_marks_only_the_current_users_visible_notifications(self):
        visible = create_notification(
            user=self.user,
            workspace=self.workspace,
            category=Notification.Category.SYSTEM,
            event=Notification.Event.CONNECTION_RESTORED,
            title="Connection restored",
            message="You are online.",
            deduplication_key="visible",
        )
        other_user = get_user_model().objects.create_user(
            email="another-recipient@example.com",
            password="Strong-password-493!",
        )
        hidden = create_notification(
            user=other_user,
            workspace=self.workspace,
            category=Notification.Category.SYSTEM,
            event=Notification.Event.CONNECTION_RESTORED,
            title="Other notification",
            message="Only for another user.",
            deduplication_key="other-user",
        )

        response = self.client.post("/notifications/read-all/")

        self.assertEqual(response.status_code, 302)
        visible.refresh_from_db()
        hidden.refresh_from_db()
        self.assertIsNotNone(visible.read_at)
        self.assertIsNone(hidden.read_at)

    def test_notification_settings_are_available_from_settings(self):
        response = self.client.get("/settings/notifications/")

        self.assertEqual(response.status_code, 200)
        self.assertContains(response, "Notification settings")
        self.assertContains(response, "In-app notification types")
        self.assertContains(response, "Personal rules")

    def test_notification_preferences_can_be_saved_from_settings(self):
        response = self.client.post(
            "/settings/notifications/",
            {
                "action": "save_preferences",
                "categories": [
                    Notification.Category.FINANCIAL,
                    Notification.Category.GOALS,
                ],
            },
        )

        self.assertEqual(response.status_code, 302)
        self.assertTrue(
            NotificationPreference.objects.get(
                user=self.user,
                category=Notification.Category.GOALS,
            ).enabled
        )
        self.assertFalse(
            NotificationPreference.objects.get(
                user=self.user,
                category=Notification.Category.TRANSACTIONS,
            ).enabled
        )

    def test_notification_center_filters_by_category_and_unread_status(self):
        create_notification(
            user=self.user,
            workspace=self.workspace,
            category=Notification.Category.FINANCIAL,
            event=Notification.Event.LOW_BALANCE,
            title="Low balance",
            message="Cash is below your limit.",
            deduplication_key="low-balance-filter",
        )
        create_notification(
            user=self.user,
            workspace=self.workspace,
            category=Notification.Category.TRANSACTIONS,
            event=Notification.Event.EXPENSE_RECORDED,
            title="Expense recorded",
            message="A recent expense was saved.",
            deduplication_key="transaction-filter",
        )

        response = self.client.get("/notifications/?category=financial")
        self.assertContains(response, "Low balance")
        self.assertNotContains(response, "Expense recorded")

        response = self.client.get("/notifications/?filter=unread")
        self.assertContains(response, "Low balance")
        self.assertContains(response, "Expense recorded")

    def test_open_notification_rejects_external_destinations(self):
        notification = create_notification(
            user=self.user,
            workspace=self.workspace,
            category=Notification.Category.SYSTEM,
            event=Notification.Event.CONNECTION_RESTORED,
            title="Connection restored",
            message="You are online.",
            target_url="https://example.com/",
            deduplication_key="unsafe-destination",
        )

        response = self.client.post(
            f"/notifications/{notification.pk}/open/"
        )

        self.assertEqual(response.status_code, 400)
        notification.refresh_from_db()
        self.assertIsNotNone(notification.read_at)
