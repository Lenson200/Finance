from decimal import Decimal

from django.db.models import Q
from django.urls import reverse
from django.utils import timezone

from apps.accounts.models import AccountAccess
from apps.notifications.models import (
    Notification,
    NotificationPreference,
    NotificationRule,
)
from apps.transactions.models import Transaction


def create_notification(
    *,
    user,
    category,
    event,
    title,
    message,
    workspace=None,
    account=None,
    transaction=None,
    priority=Notification.Priority.NORMAL,
    target_url="",
    deduplication_key="",
    scheduled_for=None,
):
    if NotificationPreference.objects.filter(
        user=user,
        category=category,
        enabled=False,
    ).exists():
        return None

    delivered_at = (
        None
        if scheduled_for and scheduled_for > timezone.now()
        else timezone.now()
    )
    defaults = {
        "workspace": workspace,
        "account": account,
        "transaction": transaction,
        "category": category,
        "event": event,
        "priority": priority,
        "title": title,
        "message": message,
        "target_url": target_url,
        "scheduled_for": scheduled_for,
        "delivered_at": delivered_at,
    }
    if deduplication_key:
        notification, _ = Notification.objects.get_or_create(
            user=user,
            deduplication_key=deduplication_key,
            defaults=defaults,
        )
    else:
        notification = Notification.objects.create(
            user=user,
            deduplication_key="",
            **defaults,
        )
    return notification


def notify_transaction_recorded(transaction):
    memberships = list(
        AccountAccess.objects.filter(
            Q(account=transaction.account)
            | Q(account=transaction.destination_account)
        )
        .select_related("membership__user", "account")
        .distinct()
    )
    event_by_kind = {
        Transaction.Kind.EXPENSE: (
            Notification.Event.EXPENSE_RECORDED,
            "Expense recorded",
            "expense",
        ),
        Transaction.Kind.INCOME: (
            Notification.Event.INCOME_RECORDED,
            "Income recorded",
            "income",
        ),
        Transaction.Kind.TRANSFER: (
            Notification.Event.TRANSFER_COMPLETED,
            "Transfer completed",
            "transfer",
        ),
    }
    event, title, kind_label = event_by_kind[transaction.kind]
    target_url = reverse("dashboard:transaction_history")
    for grant in memberships:
        user = grant.membership.user
        create_notification(
            user=user,
            workspace=transaction.account.workspace,
            account=grant.account,
            transaction=transaction,
            category=Notification.Category.TRANSACTIONS,
            event=event,
            title=title,
            message=(
                f"Your {transaction.account.currency} "
                f"{transaction.amount:,.2f} {kind_label} was recorded."
            ),
            priority=Notification.Priority.NORMAL,
            target_url=target_url,
            deduplication_key=f"transaction:{transaction.pk}:recorded:{user.pk}",
        )
        evaluate_transaction_rules(transaction, user, grant.account)


def _account_balance_in_base(account, *, exclude_transaction_id=None):
    balance = account.opening_balance * account.opening_balance_rate
    transactions = Transaction.objects.filter(
        Q(account=account) | Q(destination_account=account)
    )
    if exclude_transaction_id:
        transactions = transactions.exclude(pk=exclude_transaction_id)
    for item in transactions.order_by("occurred_at", "pk"):
        amount = item.amount_in_base
        if item.kind == Transaction.Kind.INCOME and item.account_id == account.pk:
            balance += -amount if account.is_liability else amount
        elif item.kind == Transaction.Kind.EXPENSE and item.account_id == account.pk:
            balance += amount if account.is_liability else -amount
        elif item.kind == Transaction.Kind.TRANSFER:
            if item.account_id == account.pk:
                balance -= amount
            elif item.destination_account_id == account.pk:
                balance += -amount if account.is_liability else amount
    return balance


def evaluate_transaction_rules(transaction, user, accessible_account):
    rules = NotificationRule.objects.filter(
        user=user,
        workspace=transaction.account.workspace,
        enabled=True,
    ).filter(Q(account=accessible_account) | Q(account__isnull=True))
    for rule in rules:
        if rule.kind == NotificationRule.Kind.LARGE_TRANSACTION:
            if transaction.amount_in_base < rule.threshold:
                continue
            create_notification(
                user=user,
                workspace=rule.workspace,
                account=accessible_account,
                transaction=transaction,
                category=Notification.Category.FINANCIAL,
                event=Notification.Event.LARGE_TRANSACTION,
                title="Large transaction alert",
                message=(
                    f"A {transaction.kind} of {rule.workspace.base_currency} "
                    f"{transaction.amount_in_base:,.2f} met your alert limit."
                ),
                priority=Notification.Priority.HIGH,
                target_url=reverse("dashboard:transaction_history"),
                deduplication_key=f"rule:{rule.pk}:transaction:{transaction.pk}",
            )
        elif rule.kind == NotificationRule.Kind.LOW_BALANCE:
            previous_balance = _account_balance_in_base(
                accessible_account,
                exclude_transaction_id=transaction.pk,
            )
            current_balance = _account_balance_in_base(accessible_account)
            if previous_balance > rule.threshold and current_balance <= rule.threshold:
                create_notification(
                    user=user,
                    workspace=rule.workspace,
                    account=accessible_account,
                    transaction=transaction,
                    category=Notification.Category.FINANCIAL,
                    event=Notification.Event.LOW_BALANCE,
                    title="Low balance alert",
                    message=(
                        f"{accessible_account.name} fell below your "
                        f"{rule.workspace.base_currency} {rule.threshold:,.2f} limit."
                    ),
                    priority=Notification.Priority.HIGH,
                    target_url=reverse(
                        "dashboard:account_detail",
                        kwargs={"account_id": accessible_account.pk},
                    ),
                    deduplication_key=f"rule:{rule.pk}:transaction:{transaction.pk}",
                )


def notify_goal_milestones(goal, previous_percent):
    milestone_events = (
        (25, Notification.Event.GOAL_25),
        (50, Notification.Event.GOAL_50),
        (75, Notification.Event.GOAL_75),
        (100, Notification.Event.GOAL_100),
    )
    for milestone, event in milestone_events:
        if previous_percent < milestone <= goal.progress_percent:
            create_notification(
                user=goal.created_by,
                workspace=goal.workspace,
                category=Notification.Category.GOALS,
                event=event,
                title=(
                    "Savings goal achieved"
                    if milestone == 100
                    else f"You reached {milestone}% of your goal"
                ),
                message=f"{goal.name} is {goal.progress_percent}% complete.",
                priority=(
                    Notification.Priority.HIGH
                    if milestone == 100
                    else Notification.Priority.NORMAL
                ),
                target_url=reverse("dashboard:goals"),
                deduplication_key=f"goal:{goal.pk}:milestone:{milestone}",
            )


def visible_notifications_for_user(user):
    return (
        Notification.objects.filter(user=user, delivered_at__isnull=False)
        .filter(
            Q(workspace__isnull=True)
            | Q(workspace__memberships__user=user)
        )
        .filter(
            Q(account__isnull=True)
            | Q(account__access_grants__membership__user=user)
        )
        .distinct()
    )
