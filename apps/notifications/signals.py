from django.db.models.signals import post_save
from django.dispatch import receiver

from apps.notifications.services import notify_transaction_recorded
from apps.transactions.models import Transaction


@receiver(post_save, sender=Transaction, dispatch_uid="notifications.transaction.created")
def transaction_created_notification(sender, instance, created, **kwargs):
    if created:
        notify_transaction_recorded(instance)
