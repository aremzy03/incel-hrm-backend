"""Move Annual entitlement from 21 to 20 at the next leave-year start.

Does not edit 0002 or 0014. Does not update LeaveBalance rows.
"""

import datetime

from django.db import migrations
from django.utils import timezone


def _boundary_month_day(settings_row):
    """Match leave_year_boundary_month_day: fiscal uses settings, otherwise 1 January."""
    if settings_row is not None and getattr(settings_row, "leave_year_type", None) == "FISCAL":
        month = min(max(int(settings_row.leave_year_start_month or 1), 1), 12)
        day = min(max(int(settings_row.leave_year_start_day or 1), 1), 28)
        return month, day
    return 1, 1


def _next_leave_year_start(today, settings_row):
    """First leave-year start on or after today. A start earlier this year is next year."""
    month, day = _boundary_month_day(settings_row)
    candidate = datetime.date(today.year, month, day)
    if candidate < today:
        return datetime.date(today.year + 1, month, day)
    return candidate


def _close_effective_to(row, day_before):
    if row.effective_to is not None and row.effective_to <= day_before:
        return False
    new_end = day_before
    if row.effective_from and new_end < row.effective_from:
        new_end = row.effective_from
    row.effective_to = new_end
    row.save(update_fields=["effective_to", "updated_at"])
    return True


def schedule_annual_entitlement(apps, schema_editor):
    LeaveType = apps.get_model("leave", "LeaveType")
    LeavePolicy = apps.get_model("leave", "LeavePolicy")
    LeavePolicyAssignment = apps.get_model("leave", "LeavePolicyAssignment")
    LeaveSettings = apps.get_model("leave", "LeaveSettings")

    today = timezone.localdate()
    settings_row = LeaveSettings.objects.filter(singleton_key="default").first()
    next_start = _next_leave_year_start(today, settings_row)
    day_before = next_start - datetime.timedelta(days=1)

    for leave_type in LeaveType.objects.all():
        if (leave_type.code or "").upper() != "ANNUAL":
            continue
        if leave_type.default_days != 20:
            leave_type.default_days = 20
            leave_type.save(update_fields=["default_days", "updated_at"])

        for policy in LeavePolicy.objects.filter(leave_type=leave_type, status="ACTIVE"):
            if policy.annual_entitlement != 21:
                continue
            _close_effective_to(policy, day_before)
            successor_version = (policy.version or 0) + 1
            successor = LeavePolicy.objects.create(
                name=policy.name or f"{leave_type.name} Policy",
                leave_type=leave_type,
                status="ACTIVE",
                version=successor_version,
                effective_from=next_start,
                effective_to=None,
                annual_entitlement=20,
                accrual_method=policy.accrual_method,
                accrual_rate=policy.accrual_rate,
                prorate_new_joiners=policy.prorate_new_joiners,
                carry_forward=False,
                carry_forward_max_days=policy.carry_forward_max_days,
                carry_forward_expiry_months=policy.carry_forward_expiry_months,
                forfeit_unused=policy.forfeit_unused,
                half_day_allowed=policy.half_day_allowed,
                weekend_excluded=policy.weekend_excluded,
                public_holiday_excluded=policy.public_holiday_excluded,
                forfeited_on_resignation=policy.forfeited_on_resignation,
                allow_backdated=policy.allow_backdated,
                maximum_backdate_days=policy.maximum_backdate_days,
                reliever_required=policy.reliever_required,
                requires_attachment=policy.requires_attachment,
                reliever_scope=policy.reliever_scope,
                overlap_control_enabled=policy.overlap_control_enabled,
                overlap_scope=policy.overlap_scope,
                maximum_people_absent=policy.maximum_people_absent,
                overlap_enforcement=policy.overlap_enforcement,
            )
            for assignment in policy.assignments.all():
                _close_effective_to(assignment, day_before)
                LeavePolicyAssignment.objects.create(
                    policy=successor,
                    scope_type=assignment.scope_type,
                    scope_id=assignment.scope_id or "",
                    employee_id=assignment.employee_id,
                    priority=assignment.priority,
                    effective_from=next_start,
                    effective_to=None,
                    is_active=assignment.is_active,
                )

        LeavePolicy.objects.filter(leave_type=leave_type, carry_forward=True).update(
            carry_forward=False
        )


def noop_reverse(apps, schema_editor):
    pass


class Migration(migrations.Migration):

    dependencies = [
        ("leave", "0023_leaveattachment"),
    ]

    operations = [
        migrations.RunPython(schedule_annual_entitlement, noop_reverse),
    ]
