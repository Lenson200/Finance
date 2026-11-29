from django.utils import timezone

from apps.notifications.models import Notification


def publish_due_notifications():
    return Notification.objects.filter(
        delivered_at__isnull=True,
        scheduled_for__lte=timezone.now(),
    ).update(delivered_at=timezone.now())
