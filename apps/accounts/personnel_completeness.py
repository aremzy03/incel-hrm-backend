"""Profile completeness score (0–100) for personnel records."""

from __future__ import annotations

from typing import Any

from django.utils import timezone


def _filled(value: Any) -> bool:
    if value is None:
        return False
    if isinstance(value, bool):
        return True
    if isinstance(value, str):
        return bool(value.strip())
    return True


def _qualification_marker(user, field_name: str, legacy_value) -> str:
    """A non-empty marker when the legacy column or any qualification row is filled.

    Legacy ``User`` columns stay in place for rollback. New qualifications are
    rows, so the score counts either source.
    """
    if _filled(legacy_value):
        return "filled"
    if not getattr(user, "pk", None):
        return ""
    from .models import Qualification

    for value in Qualification.objects.filter(employee_id=user.pk).values_list(
        field_name, flat=True
    ):
        if _filled(value):
            return "filled"
    return ""


def refresh_stored_completeness(user) -> int:
    """Recompute and persist the score without running user-save signals."""
    score = compute_profile_completeness(user)
    if user.completeness_score != score:
        user.__class__.objects.filter(pk=user.pk).update(
            completeness_score=score,
            updated_at=timezone.now(),
        )
        user.completeness_score = score
    return score


def compute_profile_completeness(user) -> int:
    """
    Return an integer 0–100 based on how many checklist fields are populated.

    Weights are equal per field; the checklist focuses on core identity and contact.
    Qualification school and degree count when the legacy columns or a
    qualification row has a value.
    """
    checks = [
        user.email,
        user.first_name,
        user.last_name,
        user.phone,
        user.gender,
        user.date_of_birth,
        user.staff_id,
        user.date_of_employment,
        user.job_role,
        user.state_of_origin,
        user.lga,
        user.residential_address,
        user.next_of_kin_first_name,
        user.next_of_kin_last_name,
        user.next_of_kin_phone,
        _qualification_marker(user, "school", user.qualification_school),
        _qualification_marker(user, "degree", user.qualification_degree),
    ]
    total = len(checks)
    if total == 0:
        return 0
    done = sum(1 for v in checks if _filled(v))
    return int(round(100 * done / total))
