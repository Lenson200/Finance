from apps.notifications.models import NotificationRule


def active_rules_for_user(user, workspace):
    return NotificationRule.objects.filter(
        user=user,
        workspace=workspace,
        enabled=True,
    ).select_related("account")
