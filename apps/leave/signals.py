"""Leave lifecycle hooks (termination forfeiture and annual confirmation grant)."""

from django.contrib.auth import get_user_model
from django.db.models.signals import post_delete, post_save, pre_save
from django.dispatch import receiver

from apps.accounts.models import ConfirmationStatus

from .models import LeaveAttachment

User = get_user_model()


@receiver(post_delete, sender=LeaveAttachment)
def delete_leave_attachment_file(sender, instance, **kwargs):
    """Remove the stored object when the row is deleted, including cascades."""
    name = instance.file.name
    if not name:
        return
    instance.file.storage.delete(name)


@receiver(pre_save, sender=User)
def forfeit_leave_on_deactivation(sender, instance, **kwargs):
    """When an active employee is deactivated, forfeit remaining days if policy says so."""
    if not instance.pk:
        return
    try:
        previous = sender.objects.get(pk=instance.pk)
    except sender.DoesNotExist:
        return
    instance._leave_prev_confirmation_status = previous.confirmation_status
    instance._leave_prev_confirmation_date = previous.confirmation_date
    if previous.is_active and not instance.is_active:
        from .services import forfeit_balances_on_termination

        forfeit_balances_on_termination(instance)


@receiver(post_save, sender=User)
def grant_annual_leave_on_confirmation(sender, instance, created, **kwargs):
    """Grant Annual days when staff become confirmed or the confirmation date changes.

    Skips creates. A user inserted already confirmed gets an opening balance from
    create_leave_balances_on_user_create, which uses the same month formula.
    Does not run when the save did not touch confirmation fields. The grant
    writes LeaveBalance and the ledger, not User, so this signal does not recurse.
    """
    if created:
        return
    update_fields = kwargs.get("update_fields")
    if update_fields is not None:
        fields = set(update_fields)
        if "confirmation_status" not in fields and "confirmation_date" not in fields:
            return
    if instance.confirmation_status != ConfirmationStatus.CONFIRMED:
        return
    previous_status = getattr(instance, "_leave_prev_confirmation_status", None)
    previous_date = getattr(instance, "_leave_prev_confirmation_date", None)
    became_confirmed = previous_status != ConfirmationStatus.CONFIRMED
    date_changed = previous_date != instance.confirmation_date
    if not became_confirmed and not date_changed:
        return
    from .services import grant_annual_entitlement_on_confirmation

    grant_annual_entitlement_on_confirmation(instance)
