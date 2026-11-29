import uuid
from decimal import Decimal

from django.conf import settings
from django.core.exceptions import ValidationError
from django.db import models
from django.db.models import Q
from django.utils import timezone


class Notification(models.Model):
    class Category(models.TextChoices):
        FINANCIAL = "financial", "Financial alerts"
        REMINDERS = "reminders", "Bills and payment reminders"
        TRANSACTIONS = "transactions", "Transactions"
        BUDGETS = "budgets", "Budgets"
        GOALS = "goals", "Savings and goals"
        INSIGHTS = "insights", "Smart financial insights"
        WORKSPACE = "workspace", "Workspace and collaboration"
        RECURRING = "recurring", "Recurring transactions"
        SECURITY = "security", "Security and account"
        SYSTEM = "system", "System and synchronization"

    class Event(models.TextChoices):
        LOW_BALANCE = "low_balance", "Low account balance"
        BALANCE_LIMIT = "balance_limit", "Balance below your limit"
        LARGE_TRANSACTION = "large_transaction", "Unusually large transaction"
        POSSIBLE_DUPLICATE = "possible_duplicate", "Possible duplicate transaction"
        TRANSACTION_FAILED = "transaction_failed", "Transaction failed"
        TRANSACTION_REVERSED = "transaction_reversed", "Transaction reversed"
        CREDIT_LIMIT = "credit_limit", "Credit card approaching its limit"
        RENT_DUE = "rent_due", "Rent payment reminder"
        UTILITY_DUE = "utility_due", "Electricity or water bill reminder"
        INTERNET_DUE = "internet_due", "Internet bill reminder"
        MOBILE_DUE = "mobile_due", "Mobile bill reminder"
        LOAN_DUE = "loan_due", "Loan repayment reminder"
        CARD_DUE = "card_due", "Credit card payment reminder"
        PAYMENT_OVERDUE = "payment_overdue", "Overdue payment"
        EXPENSE_RECORDED = "expense_recorded", "Expense recorded"
        INCOME_RECORDED = "income_recorded", "Income recorded"
        TRANSFER_COMPLETED = "transfer_completed", "Transfer completed"
        TRANSACTION_EDITED = "transaction_edited", "Transaction edited"
        RECEIPT_ATTACHED = "receipt_attached", "Receipt attached"
        IMPORT_REVIEW = "import_review", "Imported transactions awaiting review"
        BUDGET_50 = "budget_50", "50% of budget used"
        BUDGET_75 = "budget_75", "75% of budget used"
        BUDGET_90 = "budget_90", "90% of budget used"
        BUDGET_EXCEEDED = "budget_exceeded", "Budget exceeded"
        SPENDING_HIGHER = "spending_higher", "Spending higher than last month"
        GOAL_25 = "goal_25", "Savings goal reached 25%"
        GOAL_50 = "goal_50", "Savings goal reached 50%"
        GOAL_75 = "goal_75", "Savings goal reached 75%"
        GOAL_100 = "goal_100", "Savings goal achieved"
        GOAL_CONTRIBUTION = "goal_contribution", "Savings contribution reminder"
        GOAL_DEADLINE = "goal_deadline", "Goal deadline approaching"
        GOAL_BEHIND = "goal_behind", "Savings progress behind schedule"
        SPENDING_INCREASED = "spending_increased", "Spending increased this month"
        SAVINGS_IMPROVED = "savings_improved", "Savings rate improved"
        TOP_CATEGORY_CHANGED = "top_category_changed", "Highest spending category changed"
        RECURRING_IDENTIFIED = "recurring_identified", "Recurring expenses identified"
        UNUSUAL_SPENDING = "unusual_spending", "Unusual spending pattern"
        SUBSCRIPTION_SAVINGS = "subscription_savings", "Potential subscription savings"
        WORKSPACE_INVITATION = "workspace_invitation", "Workspace invitation"
        MEMBER_JOINED = "member_joined", "Member joined workspace"
        MEMBER_REMOVED = "member_removed", "Member removed from workspace"
        ROLE_CHANGED = "role_changed", "Workspace role changed"
        SHARED_TRANSACTION = "shared_transaction", "Shared transaction added"
        SHARED_RECORD_UPDATED = "shared_record_updated", "Shared financial record updated"
        SALARY_EXPECTED = "salary_expected", "Salary expected"
        RENT_SCHEDULED = "rent_scheduled", "Rent scheduled"
        SUBSCRIPTION_DUE = "subscription_due", "Subscription due"
        RECURRING_CREATED = "recurring_created", "Recurring transaction created"
        RECURRING_FAILED = "recurring_failed", "Recurring transaction failed"
        NEW_LOGIN = "new_login", "New login"
        PASSWORD_CHANGED = "password_changed", "Password changed"
        EMAIL_CHANGED = "email_changed", "Email address changed"
        NEW_DEVICE = "new_device", "New device detected"
        ACCESS_CHANGED = "access_changed", "Workspace access changed"
        ACCOUNT_RECOVERY = "account_recovery", "Account recovery activity"
        OFFLINE_ACTIVATED = "offline_activated", "Offline mode activated"
        CONNECTION_RESTORED = "connection_restored", "Connection restored"
        TRANSACTIONS_SYNCED = "transactions_synced", "Transactions synchronized"
        SYNC_FAILED = "sync_failed", "Synchronization failed"
        OFFLINE_CONFLICT = "offline_conflict", "Conflicting offline changes"
        BACKUP_COMPLETED = "backup_completed", "Backup completed"
        BACKUP_FAILED = "backup_failed", "Backup failed"
        APP_UPDATE = "app_update", "Application update available"
        AI_USAGE_LIMIT = "ai_usage_limit", "AI usage limit"

    class Priority(models.TextChoices):
        LOW = "low", "Low"
        NORMAL = "normal", "Normal"
        HIGH = "high", "High"

    id = models.UUIDField(primary_key=True, default=uuid.uuid4, editable=False)
    user = models.ForeignKey(
        settings.AUTH_USER_MODEL,
        on_delete=models.CASCADE,
        related_name="in_app_notifications",
    )
    workspace = models.ForeignKey(
        "workspaces.Workspace",
        on_delete=models.CASCADE,
        related_name="notifications",
        null=True,
        blank=True,
    )
    account = models.ForeignKey(
        "accounts.Account",
        on_delete=models.SET_NULL,
        related_name="notifications",
        null=True,
        blank=True,
    )
    transaction = models.ForeignKey(
        "transactions.Transaction",
        on_delete=models.SET_NULL,
        related_name="notifications",
        null=True,
        blank=True,
    )
    category = models.CharField(max_length=16, choices=Category.choices)
    event = models.CharField(max_length=32, choices=Event.choices)
    priority = models.CharField(
        max_length=8,
        choices=Priority.choices,
        default=Priority.NORMAL,
    )
    title = models.CharField(max_length=160)
    message = models.CharField(max_length=500)
    target_url = models.CharField(max_length=500, blank=True)
    deduplication_key = models.CharField(max_length=180, blank=True)
    created_at = models.DateTimeField(default=timezone.now)
    read_at = models.DateTimeField(null=True, blank=True)
    scheduled_for = models.DateTimeField(null=True, blank=True)
    delivered_at = models.DateTimeField(default=timezone.now, null=True, blank=True)

    class Meta:
        ordering = ["-created_at", "-id"]
        constraints = [
            models.UniqueConstraint(
                fields=("user", "deduplication_key"),
                condition=~Q(deduplication_key=""),
                name="notifications_unique_user_dedupe_key",
            ),
        ]
        indexes = [
            models.Index(fields=("user", "read_at", "created_at")),
            models.Index(fields=("user", "category", "created_at")),
        ]

    def clean(self):
        super().clean()
        if self.account_id and self.workspace_id:
            if self.account.workspace_id != self.workspace_id:
                raise ValidationError(
                    {"account": "Notification account must belong to its workspace."}
                )
        if self.transaction_id and self.workspace_id:
            if self.transaction.account.workspace_id != self.workspace_id:
                raise ValidationError(
                    {"transaction": "Notification transaction must belong to its workspace."}
                )
        if self.scheduled_for and self.scheduled_for > timezone.now():
            self.delivered_at = None

    @property
    def is_read(self):
        return self.read_at is not None


class NotificationPreference(models.Model):
    user = models.ForeignKey(
        settings.AUTH_USER_MODEL,
        on_delete=models.CASCADE,
        related_name="notification_preferences",
    )
    category = models.CharField(max_length=16, choices=Notification.Category.choices)
    enabled = models.BooleanField(default=True)

    class Meta:
        constraints = [
            models.UniqueConstraint(
                fields=("user", "category"),
                name="notifications_unique_user_category",
            ),
        ]
        ordering = ["category"]


class NotificationRule(models.Model):
    class Kind(models.TextChoices):
        LOW_BALANCE = "low_balance", "Low balance"
        LARGE_TRANSACTION = "large_transaction", "Large transaction"

    user = models.ForeignKey(
        settings.AUTH_USER_MODEL,
        on_delete=models.CASCADE,
        related_name="notification_rules",
    )
    workspace = models.ForeignKey(
        "workspaces.Workspace",
        on_delete=models.CASCADE,
        related_name="notification_rules",
    )
    account = models.ForeignKey(
        "accounts.Account",
        on_delete=models.CASCADE,
        related_name="notification_rules",
        null=True,
        blank=True,
    )
    kind = models.CharField(max_length=24, choices=Kind.choices)
    threshold = models.DecimalField(max_digits=14, decimal_places=2)
    enabled = models.BooleanField(default=True)
    created_at = models.DateTimeField(auto_now_add=True)

    class Meta:
        ordering = ["kind", "account__name", "created_at"]

    def clean(self):
        super().clean()
        errors = {}
        if self.threshold is None or self.threshold <= Decimal("0"):
            errors["threshold"] = "Enter an alert limit greater than zero."
        if self.kind == self.Kind.LOW_BALANCE and not self.account_id:
            errors["account"] = "Choose an account for a low-balance alert."
        if self.account_id and self.workspace_id:
            if self.account.workspace_id != self.workspace_id:
                errors["account"] = "Choose an account in this workspace."
        if errors:
            raise ValidationError(errors)

    def save(self, *args, **kwargs):
        self.full_clean()
        return super().save(*args, **kwargs)
