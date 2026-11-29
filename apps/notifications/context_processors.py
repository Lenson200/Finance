from apps.notifications.services import visible_notifications_for_user


def notification_context(request):
    if not request.user.is_authenticated:
        return {}
    return {
        "unread_notification_count": visible_notifications_for_user(
            request.user
        ).filter(read_at__isnull=True).count()
    }
