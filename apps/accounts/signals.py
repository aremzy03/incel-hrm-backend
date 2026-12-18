"""Signal handlers for the accounts app."""

from django.db.models.signals import post_delete, post_save
from django.dispatch import receiver
from django.utils import timezone

from .models import (
    Certification,
    DepartmentMembership,
    PersonnelDocument,
    Qualification,
    Role,
    RoleName,
    User,
    UserRole,
    get_or_create_management_department,
)
from .personnel_files import delete_stored_personnel_file


@receiver(post_save, sender=User)
def assign_employee_role_on_create(sender, instance, created, **kwargs):
    """Assign the EMPLOYEE role to every newly created user."""
    if created:
        role = Role.objects.filter(name=RoleName.EMPLOYEE).first()
        if role:
            UserRole.objects.get_or_create(user=instance, role=role)


@receiver(post_save, sender=User)
def create_leave_balances_on_user_create(sender, instance, created, **kwargs):
    """Create default leave balances for newly created users."""
    if created:
        from apps.leave.models import LeaveBalance, LeaveType
        from apps.leave.services import (
            get_annual_entitlement,
            get_eligible_leave_types,
            leave_year_for_date,
            opening_annual_allocated_days,
        )

        today = timezone.localdate()
        calendar_year = today.year
        for leave_type in get_eligible_leave_types(instance):
            if (leave_type.code or "").upper() == LeaveType.Code.ANNUAL:
                year = leave_year_for_date(today)
                allocated = opening_annual_allocated_days(instance, leave_type, year)
            else:
                year = calendar_year
                allocated = get_annual_entitlement(leave_type, employee=instance)
            LeaveBalance.objects.get_or_create(
                employee=instance,
                leave_type=leave_type,
                year=year,
                defaults={"allocated_days": allocated},
            )


@receiver(post_save, sender=UserRole)
def add_line_manager_to_management_department(sender, instance, created, **kwargs):
    """
    Ensure LINE_MANAGER users are members of the Management department.

    This is intentionally enforced at the signal level so it applies to:
    - API role assignment
    - admin edits
    - any future code path that creates UserRole rows
    """
    if not created:
        return
    role = getattr(instance, "role", None)
    if not role or role.name != RoleName.LINE_MANAGER:
        return

    mgmt = get_or_create_management_department()
    DepartmentMembership.objects.get_or_create(user=instance.user, department=mgmt)


@receiver(post_delete, sender=PersonnelDocument)
def delete_personnel_document_file(sender, instance, **kwargs):
    """Remove the stored object when a profile document row is deleted."""
    delete_stored_personnel_file(instance.file)


@receiver(post_delete, sender=Qualification)
def delete_qualification_file(sender, instance, **kwargs):
    """Remove the stored object when a qualification row is deleted."""
    delete_stored_personnel_file(instance.file)


@receiver(post_delete, sender=Certification)
def delete_certification_file(sender, instance, **kwargs):
    """Remove the stored object when a certification row is deleted."""
    delete_stored_personnel_file(instance.file)
