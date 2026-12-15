"""Annual leave is limited to staff confirmed with a date.

Covers eligibility, request gates, the month formula, the confirmation grant,
the used-plus-pending floor, no mid-year top-up, no Annual carry-forward,
and the 21-to-20 entitlement switch.
"""

import datetime
import importlib
from decimal import Decimal

from django.apps import apps as django_apps
from django.contrib.auth import get_user_model
from django.urls import reverse
from django.utils import timezone
from rest_framework import status
from rest_framework.test import APITestCase

from apps.accounts.models import ConfirmationStatus, Department, Role, RoleName, UserRole
from apps.leave.messages import annual_not_eligible, policy_annual_carry_forward_disabled

schedule_annual_entitlement = importlib.import_module(
    "apps.leave.migrations.0024_annual_confirmation_entitlement"
).schedule_annual_entitlement
from apps.leave.models import (
    AccrualMethod,
    BalanceTransactionSource,
    BalanceTransactionType,
    LeaveBalance,
    LeaveBalanceTransaction,
    LeavePolicy,
    LeavePolicyStatus,
    LeaveRequest,
    LeaveRequestStatus,
    LeaveType,
)
from apps.leave.services import (
    annual_leave_allowed,
    confirmed_annual_days,
    entitlement_for_confirmed_year,
    get_active_policy,
    get_annual_entitlement,
    get_eligible_leave_types,
    get_leave_settings,
    leave_year_end_date,
    leave_year_for_date,
    leave_year_start_date,
    preview_or_run_accrual,
)

User = get_user_model()

ANNUAL_BLOCKED = annual_not_eligible()
YEAR_START = datetime.date(2026, 1, 1)
YEAR_END = datetime.date(2026, 12, 31)
ONE_DAY = datetime.date(2026, 3, 16)  # Monday, not a 2026 public holiday


def _codes(user):
    return set(get_eligible_leave_types(user).values_list("code", flat=True))


def _role(name):
    role, _ = Role.objects.get_or_create(name=name, defaults={"description": name})
    return role


def _user(email, *roles, **extra):
    user = User.objects.create_user(email=email, password="testpass123", **extra)
    for role_name in roles:
        UserRole.objects.get_or_create(user=user, role=_role(role_name))
    return user


def _next_leave_year_start(today=None):
    today = today or timezone.localdate()
    settings_row = get_leave_settings()
    start = leave_year_start_date(today.year, settings_row)
    if start < today:
        return leave_year_start_date(today.year + 1, settings_row)
    return start


class EligibleLeaveTypeTests(APITestCase):
    def setUp(self):
        _role(RoleName.EMPLOYEE)
        self.department = Department.objects.create(name="Annual Gate Dept")

    def _employee(self, email, *, gender, status, confirmation_date=None):
        return _user(
            email,
            RoleName.EMPLOYEE,
            gender=gender,
            department=self.department,
            confirmation_status=status,
            confirmation_date=confirmation_date,
        )

    def test_annual_omitted_unless_confirmed_with_a_date(self):
        pending = self._employee(
            "pending-annual@test.com",
            gender="FEMALE",
            status=ConfirmationStatus.PENDING,
        )
        blank = self._employee(
            "blank-annual@test.com",
            gender="MALE",
            status="",
        )
        not_applicable = self._employee(
            "na-annual@test.com",
            gender="MALE",
            status=ConfirmationStatus.NOT_APPLICABLE,
        )
        confirmed_no_date = self._employee(
            "confirmed-nodate@test.com",
            gender="FEMALE",
            status=ConfirmationStatus.CONFIRMED,
            confirmation_date=None,
        )
        confirmed = self._employee(
            "confirmed-annual@test.com",
            gender="FEMALE",
            status=ConfirmationStatus.CONFIRMED,
            confirmation_date=datetime.date(2026, 1, 15),
        )

        for employee in (pending, blank, not_applicable, confirmed_no_date):
            codes = _codes(employee)
            self.assertNotIn(LeaveType.Code.ANNUAL, codes, employee.email)
            self.assertIn(LeaveType.Code.SICK, codes, employee.email)
            self.assertFalse(annual_leave_allowed(employee))

        confirmed_codes = _codes(confirmed)
        self.assertIn(LeaveType.Code.ANNUAL, confirmed_codes)
        self.assertIn(LeaveType.Code.SICK, confirmed_codes)
        self.assertTrue(annual_leave_allowed(confirmed))

    def test_gender_rules_still_apply_with_and_without_annual(self):
        woman = self._employee(
            "woman-annual@test.com",
            gender="FEMALE",
            status=ConfirmationStatus.CONFIRMED,
            confirmation_date=datetime.date(2020, 1, 1),
        )
        man = self._employee(
            "man-annual@test.com",
            gender="MALE",
            status=ConfirmationStatus.CONFIRMED,
            confirmation_date=datetime.date(2020, 1, 1),
        )
        unconfirmed_woman = self._employee(
            "woman-pending@test.com",
            gender="FEMALE",
            status=ConfirmationStatus.PENDING,
        )
        unconfirmed_man = self._employee(
            "man-na@test.com",
            gender="MALE",
            status=ConfirmationStatus.NOT_APPLICABLE,
        )

        self.assertIn(LeaveType.Code.MATERNITY, _codes(woman))
        self.assertNotIn(LeaveType.Code.PATERNITY, _codes(woman))
        self.assertIn(LeaveType.Code.ANNUAL, _codes(woman))

        self.assertIn(LeaveType.Code.PATERNITY, _codes(man))
        self.assertNotIn(LeaveType.Code.MATERNITY, _codes(man))
        self.assertIn(LeaveType.Code.ANNUAL, _codes(man))

        self.assertIn(LeaveType.Code.MATERNITY, _codes(unconfirmed_woman))
        self.assertNotIn(LeaveType.Code.PATERNITY, _codes(unconfirmed_woman))
        self.assertNotIn(LeaveType.Code.ANNUAL, _codes(unconfirmed_woman))

        self.assertIn(LeaveType.Code.PATERNITY, _codes(unconfirmed_man))
        self.assertNotIn(LeaveType.Code.MATERNITY, _codes(unconfirmed_man))
        self.assertNotIn(LeaveType.Code.ANNUAL, _codes(unconfirmed_man))


class ConfirmedAnnualDaysTests(APITestCase):
    def test_month_formula_at_20_days(self):
        cases = (
            (datetime.date(2026, 1, 1), 20),
            (datetime.date(2026, 1, 15), 20),
            (datetime.date(2026, 1, 31), 20),
            (datetime.date(2025, 11, 2), 20),
            (datetime.date(2026, 3, 15), 17),
            (datetime.date(2026, 6, 23), 12),
            (datetime.date(2026, 7, 23), 10),
            (datetime.date(2026, 12, 23), 2),
        )
        for confirmation_date, expected in cases:
            self.assertEqual(
                confirmed_annual_days(confirmation_date, 20, YEAR_START, YEAR_END),
                expected,
                confirmation_date.isoformat(),
            )

    def test_day_of_month_does_not_change_the_count(self):
        pairs = (
            (datetime.date(2026, 3, 1), datetime.date(2026, 3, 31), 17),
            (datetime.date(2026, 6, 1), datetime.date(2026, 6, 23), 12),
            (datetime.date(2026, 7, 1), datetime.date(2026, 7, 23), 10),
            (datetime.date(2026, 12, 1), datetime.date(2026, 12, 23), 2),
        )
        for early, late, expected in pairs:
            self.assertEqual(
                confirmed_annual_days(early, 20, YEAR_START, YEAR_END),
                confirmed_annual_days(late, 20, YEAR_START, YEAR_END),
            )
            self.assertEqual(
                confirmed_annual_days(early, 20, YEAR_START, YEAR_END),
                expected,
            )


class AnnualRequestGateTests(APITestCase):
    def setUp(self):
        _role(RoleName.EMPLOYEE)
        _role(RoleName.HR)
        _role(RoleName.LINE_MANAGER)
        _role(RoleName.EXECUTIVE_DIRECTOR)
        self.department = Department.objects.create(name="Annual Request Dept")
        self.hr_department, _ = Department.objects.get_or_create(name="Human Resources (HR)")
        self.annual = LeaveType.objects.get(code=LeaveType.Code.ANNUAL)
        self.sick = LeaveType.objects.get(code=LeaveType.Code.SICK)
        self.employee = _user(
            "unconfirmed-request@test.com",
            RoleName.EMPLOYEE,
            department=self.department,
            confirmation_status=ConfirmationStatus.PENDING,
        )
        self.hr = _user(
            "hr-annual-gate@test.com",
            RoleName.HR,
            department=self.hr_department,
        )
        self.line_manager = _user(
            "lm-annual-gate@test.com",
            RoleName.LINE_MANAGER,
            department=self.department,
        )
        self.ed = _user(
            "ed-annual-gate@test.com",
            RoleName.EXECUTIVE_DIRECTOR,
        )
        self.department.line_manager = self.line_manager
        self.department.save(update_fields=["line_manager", "updated_at"])
        self.list_url = reverse("leave-request-list")
        self.reconcile_url = reverse("leave-request-reconcile")

    def _payload(self, leave_type):
        return {
            "leave_type": str(leave_type.id),
            "start_date": ONE_DAY.isoformat(),
            "end_date": ONE_DAY.isoformat(),
            "reason": "Need the day",
            "is_emergency": False,
        }

    def test_unconfirmed_employee_cannot_request_annual_but_can_request_sick(self):
        self.client.force_authenticate(self.employee)
        annual = self.client.post(self.list_url, self._payload(self.annual), format="json")
        self.assertEqual(annual.status_code, status.HTTP_400_BAD_REQUEST)
        self.assertIn(ANNUAL_BLOCKED, str(annual.data))

        sick = self.client.post(self.list_url, self._payload(self.sick), format="json")
        self.assertEqual(sick.status_code, status.HTTP_201_CREATED, sick.data)
        created = LeaveRequest.objects.get(employee=self.employee, leave_type=self.sick)
        self.assertEqual(created.status, LeaveRequestStatus.DRAFT)

    def test_submit_of_annual_draft_by_unconfirmed_employee_is_rejected(self):
        draft = LeaveRequest.objects.create(
            employee=self.employee,
            leave_type=self.annual,
            start_date=ONE_DAY,
            end_date=ONE_DAY,
            status=LeaveRequestStatus.DRAFT,
            total_working_days=Decimal("1.00"),
        )
        self.client.force_authenticate(self.employee)
        response = self.client.post(reverse("leave-request-submit", args=[draft.id]))
        self.assertEqual(response.status_code, status.HTTP_400_BAD_REQUEST)
        self.assertIn(ANNUAL_BLOCKED, str(response.data))
        draft.refresh_from_db()
        self.assertEqual(draft.status, LeaveRequestStatus.DRAFT)

    def test_reconcile_annual_rejected_for_unconfirmed_employee_sick_succeeds(self):
        self.client.force_authenticate(self.hr)
        annual = self.client.post(
            self.reconcile_url,
            {
                "employee": str(self.employee.id),
                "leave_type": str(self.annual.id),
                "start_date": ONE_DAY.isoformat(),
                "end_date": ONE_DAY.isoformat(),
                "reason": "Backdated annual",
                "reconciliation_note": "Should be blocked",
            },
            format="json",
        )
        self.assertEqual(annual.status_code, status.HTTP_400_BAD_REQUEST)
        self.assertIn(ANNUAL_BLOCKED, str(annual.data))
        self.assertFalse(
            LeaveRequest.objects.filter(employee=self.employee, leave_type=self.annual).exists()
        )

        sick = self.client.post(
            self.reconcile_url,
            {
                "employee": str(self.employee.id),
                "leave_type": str(self.sick.id),
                "start_date": ONE_DAY.isoformat(),
                "end_date": ONE_DAY.isoformat(),
                "reason": "Backdated sick",
                "reconciliation_note": "Confirmed with the line manager",
            },
            format="json",
        )
        self.assertEqual(sick.status_code, status.HTTP_201_CREATED, sick.data)
        self.assertEqual(sick.data["status"], LeaveRequestStatus.APPROVED)
        self.assertTrue(sick.data["is_reconciled"])

    def test_approve_stays_pending_until_confirmed_and_balance_covers(self):
        request = LeaveRequest.objects.create(
            employee=self.employee,
            leave_type=self.annual,
            start_date=ONE_DAY,
            end_date=ONE_DAY,
            status=LeaveRequestStatus.PENDING_MANAGER,
            total_working_days=Decimal("1.00"),
        )
        approve_url = reverse("leave-request-approve", args=[request.id])
        self.client.force_authenticate(self.line_manager)
        blocked = self.client.post(approve_url, {"comment": "ok"}, format="json")
        self.assertEqual(blocked.status_code, status.HTTP_400_BAD_REQUEST)
        self.assertIn(ANNUAL_BLOCKED, str(blocked.data))
        request.refresh_from_db()
        self.assertEqual(request.status, LeaveRequestStatus.PENDING_MANAGER)
        self.assertNotEqual(request.status, LeaveRequestStatus.CANCELLED)

        self.employee.confirmation_status = ConfirmationStatus.CONFIRMED
        self.employee.confirmation_date = datetime.date(2020, 1, 1)
        self.employee.save(
            update_fields=["confirmation_status", "confirmation_date", "updated_at"]
        )
        balance = LeaveBalance.objects.get(
            employee=self.employee,
            leave_type=self.annual,
            year=ONE_DAY.year,
        )
        self.assertGreaterEqual(balance.allocated_days, Decimal("1.00"))

        self.client.force_authenticate(self.line_manager)
        manager = self.client.post(approve_url, {"comment": "ok"}, format="json")
        self.assertEqual(manager.status_code, status.HTTP_200_OK, manager.data)
        request.refresh_from_db()
        self.assertEqual(request.status, LeaveRequestStatus.PENDING_HR)

        self.client.force_authenticate(self.hr)
        hr = self.client.post(approve_url, {"comment": "ok"}, format="json")
        self.assertEqual(hr.status_code, status.HTTP_200_OK, hr.data)

        self.client.force_authenticate(self.ed)
        ed = self.client.post(approve_url, {"comment": "ok"}, format="json")
        self.assertEqual(ed.status_code, status.HTTP_200_OK, ed.data)
        request.refresh_from_db()
        self.assertEqual(request.status, LeaveRequestStatus.APPROVED)
        balance.refresh_from_db()
        self.assertEqual(balance.used_days, Decimal("1.00"))

    def test_approve_fails_when_balance_does_not_cover_and_stays_pending(self):
        employee = _user(
            "short-balance@test.com",
            RoleName.EMPLOYEE,
            department=self.department,
            confirmation_status=ConfirmationStatus.CONFIRMED,
            confirmation_date=datetime.date(2020, 1, 1),
        )
        balance, _ = LeaveBalance.objects.update_or_create(
            employee=employee,
            leave_type=self.annual,
            year=ONE_DAY.year,
            defaults={
                "allocated_days": Decimal("0.00"),
                "used_days": Decimal("0.00"),
                "pending_days": Decimal("0.00"),
            },
        )
        balance.allocated_days = Decimal("0.00")
        balance.used_days = Decimal("0.00")
        balance.pending_days = Decimal("0.00")
        balance.save(update_fields=["allocated_days", "used_days", "pending_days", "updated_at"])
        request = LeaveRequest.objects.create(
            employee=employee,
            leave_type=self.annual,
            start_date=ONE_DAY,
            end_date=ONE_DAY,
            status=LeaveRequestStatus.PENDING_ED,
            total_working_days=Decimal("1.00"),
        )
        self.client.force_authenticate(self.ed)
        response = self.client.post(
            reverse("leave-request-approve", args=[request.id]),
            {"comment": "ok"},
            format="json",
        )
        self.assertEqual(response.status_code, status.HTTP_400_BAD_REQUEST)
        self.assertIn("leave_balance", response.data)
        request.refresh_from_db()
        self.assertEqual(request.status, LeaveRequestStatus.PENDING_ED)
        self.assertNotEqual(request.status, LeaveRequestStatus.CANCELLED)


class ConfirmationGrantTests(APITestCase):
    def setUp(self):
        _role(RoleName.EMPLOYEE)
        self.annual = LeaveType.objects.get(code=LeaveType.Code.ANNUAL)
        self.as_of = timezone.localdate()
        self.settings_row = get_leave_settings()
        self.year = leave_year_for_date(self.as_of, self.settings_row)
        self.year_start = leave_year_start_date(self.year, self.settings_row)
        self.year_end = leave_year_end_date(self.year, self.settings_row)

    def _expected(self, employee, confirmation_date):
        full = entitlement_for_confirmed_year(
            employee,
            self.annual,
            confirmation_date,
            self.year_start,
            self.year_end,
        )
        return confirmed_annual_days(
            confirmation_date, full, self.year_start, self.year_end
        ), full

    def _balance(self, employee):
        return LeaveBalance.objects.get(
            employee=employee, leave_type=self.annual, year=self.year
        )

    def _ledger(self, balance):
        return LeaveBalanceTransaction.objects.filter(
            leave_balance=balance,
            transaction_type=BalanceTransactionType.ADJUST,
            source=BalanceTransactionSource.HR_ADJUST,
        )

    def test_grant_sets_balance_and_recalculates_only_when_the_date_changes(self):
        employee = _user(
            "grant-annual@test.com",
            RoleName.EMPLOYEE,
            confirmation_status=ConfirmationStatus.PENDING,
        )
        first_date = datetime.date(self.year, 3, 15)
        employee.confirmation_status = ConfirmationStatus.CONFIRMED
        employee.confirmation_date = first_date
        employee.save(update_fields=["confirmation_status", "confirmation_date", "updated_at"])

        expected, full = self._expected(employee, first_date)
        if full == 21:
            self.assertEqual(expected, 18)
        elif full == 20:
            self.assertEqual(expected, 17)
        balance = self._balance(employee)
        self.assertEqual(balance.allocated_days, Decimal(expected))
        self.assertEqual(self._ledger(balance).count(), 1)

        employee.save(update_fields=["confirmation_status", "confirmation_date", "updated_at"])
        balance.refresh_from_db()
        self.assertEqual(balance.allocated_days, Decimal(expected))
        self.assertEqual(self._ledger(balance).count(), 1)

        later = datetime.date(self.year, 7, 23)
        employee.confirmation_date = later
        employee.save(update_fields=["confirmation_date", "updated_at"])
        later_expected, later_full = self._expected(employee, later)
        if later_full == 21:
            self.assertEqual(later_expected, 11)
        elif later_full == 20:
            self.assertEqual(later_expected, 10)
        balance.refresh_from_db()
        self.assertEqual(balance.allocated_days, Decimal(later_expected))
        self.assertEqual(self._ledger(balance).count(), 2)
        self.assertNotEqual(later_expected, expected)

    def test_allocation_is_never_reduced_below_used_plus_pending(self):
        employee = _user(
            "floor-annual@test.com",
            RoleName.EMPLOYEE,
            confirmation_status=ConfirmationStatus.PENDING,
        )
        LeaveBalance.objects.create(
            employee=employee,
            leave_type=self.annual,
            year=self.year,
            allocated_days=Decimal("10.00"),
            used_days=Decimal("4.00"),
            pending_days=Decimal("4.00"),
        )
        confirmation_date = datetime.date(self.year, 12, 23)
        employee.confirmation_status = ConfirmationStatus.CONFIRMED
        employee.confirmation_date = confirmation_date
        employee.save(update_fields=["confirmation_status", "confirmation_date", "updated_at"])

        formula, _full = self._expected(employee, confirmation_date)
        self.assertLess(formula, 8)
        balance = self._balance(employee)
        self.assertEqual(balance.allocated_days, Decimal("8.00"))
        self.assertGreaterEqual(
            balance.allocated_days,
            balance.used_days + balance.pending_days,
        )

    def test_later_accrual_does_not_top_up_a_mid_year_grant(self):
        on_date = datetime.date(self.year, 7, 23)
        # Seeded policies start on the migration date, which can be after July.
        policy = get_active_policy(self.annual)
        self.assertIsNotNone(policy)
        LeavePolicy.objects.filter(pk=policy.pk).update(
            annual_entitlement=20,
            accrual_method=AccrualMethod.MONTHLY,
            prorate_new_joiners=False,
            effective_from=datetime.date(2020, 1, 1),
        )
        employee = _user(
            "midyear-annual@test.com",
            RoleName.EMPLOYEE,
            confirmation_status=ConfirmationStatus.PENDING,
            date_joined=timezone.make_aware(datetime.datetime(2020, 1, 1, 9, 0, 0)),
        )
        employee.confirmation_status = ConfirmationStatus.CONFIRMED
        employee.confirmation_date = on_date
        employee.save(update_fields=["confirmation_status", "confirmation_date", "updated_at"])

        balance = self._balance(employee)
        self.assertEqual(balance.allocated_days, Decimal("10.00"))

        preview_or_run_accrual(
            as_of=datetime.date(self.year, 11, 1),
            year=self.year,
            month=11,
            include_rollover=False,
            include_monthly=True,
            include_weekly=False,
            include_anniversary=False,
            include_carry_expiry=False,
            dry_run=False,
        )
        preview_or_run_accrual(
            as_of=datetime.date(self.year, 1, 1),
            year=self.year,
            include_rollover=True,
            include_monthly=False,
            include_weekly=False,
            include_anniversary=False,
            include_carry_expiry=False,
            dry_run=False,
        )
        balance.refresh_from_db()
        self.assertEqual(balance.allocated_days, Decimal("10.00"))


class AnnualCarryForwardTests(APITestCase):
    def setUp(self):
        _role(RoleName.EMPLOYEE)
        _role(RoleName.HR)
        self.department = Department.objects.create(name="Carry Dept")
        self.hr_department, _ = Department.objects.get_or_create(name="Human Resources (HR)")
        self.annual = LeaveType.objects.get(code=LeaveType.Code.ANNUAL)
        self.casual = LeaveType.objects.get(code=LeaveType.Code.CASUAL)
        self.hr = _user(
            "hr-carry@test.com",
            RoleName.HR,
            department=self.hr_department,
        )

    def test_annual_rollover_does_not_carry_and_casual_still_does(self):
        annual_policy = get_active_policy(self.annual)
        self.assertIsNotNone(annual_policy)
        LeavePolicy.objects.filter(pk=annual_policy.pk).update(
            carry_forward=True,
            carry_forward_max_days=Decimal("5.00"),
            accrual_method=AccrualMethod.UPFRONT,
            prorate_new_joiners=False,
            effective_from=datetime.date(2020, 1, 1),
            effective_to=None,
        )
        annual_policy.refresh_from_db()
        casual_policy = get_active_policy(self.casual)
        self.assertIsNotNone(casual_policy)
        LeavePolicy.objects.filter(pk=casual_policy.pk).update(
            carry_forward=True,
            carry_forward_max_days=Decimal("5.00"),
            annual_entitlement=5,
            accrual_method=AccrualMethod.UPFRONT,
            prorate_new_joiners=False,
            effective_from=datetime.date(2020, 1, 1),
            effective_to=None,
        )

        employee = _user(
            "carry-annual@test.com",
            RoleName.EMPLOYEE,
            department=self.department,
            confirmation_status=ConfirmationStatus.CONFIRMED,
            confirmation_date=datetime.date(2020, 1, 1),
            date_joined=timezone.make_aware(datetime.datetime(2020, 1, 1, 9, 0, 0)),
        )
        LeaveBalance.objects.filter(employee=employee).delete()
        LeaveBalance.objects.create(
            employee=employee,
            leave_type=self.annual,
            year=2025,
            allocated_days=Decimal("21.00"),
            used_days=Decimal("10.00"),
            pending_days=Decimal("0.00"),
        )
        LeaveBalance.objects.create(
            employee=employee,
            leave_type=self.casual,
            year=2025,
            allocated_days=Decimal("8.00"),
            used_days=Decimal("0.00"),
            pending_days=Decimal("0.00"),
        )

        preview_or_run_accrual(
            as_of=datetime.date(2026, 1, 1),
            year=2026,
            include_rollover=True,
            include_monthly=False,
            include_weekly=False,
            include_anniversary=False,
            include_carry_expiry=False,
            dry_run=False,
        )

        annual_2026 = LeaveBalance.objects.get(
            employee=employee, leave_type=self.annual, year=2026
        )
        entitlement = Decimal(annual_policy.annual_entitlement)
        self.assertEqual(annual_2026.carried_forward_days, Decimal("0.00"))
        self.assertEqual(annual_2026.allocated_days, entitlement)
        self.assertFalse(
            LeaveBalanceTransaction.objects.filter(
                leave_balance=annual_2026,
                transaction_type=BalanceTransactionType.CARRY_FORWARD,
            ).exists()
        )
        annual_2025 = LeaveBalance.objects.get(
            employee=employee, leave_type=self.annual, year=2025
        )
        self.assertEqual(annual_2025.allocated_days, Decimal("10.00"))

        casual_2026 = LeaveBalance.objects.get(
            employee=employee, leave_type=self.casual, year=2026
        )
        self.assertEqual(casual_2026.carried_forward_days, Decimal("5.00"))
        self.assertEqual(casual_2026.allocated_days, Decimal("10.00"))

    def test_policy_serializer_rejects_annual_carry_forward(self):
        self.client.force_authenticate(self.hr)
        url = reverse("leave-policy-list")
        annual = self.client.post(
            url,
            {
                "name": "Annual with carry",
                "leave_type": str(self.annual.id),
                "annual_entitlement": 20,
                "carry_forward": True,
            },
            format="json",
        )
        self.assertEqual(annual.status_code, status.HTTP_400_BAD_REQUEST)
        self.assertIn(policy_annual_carry_forward_disabled(), str(annual.data))
        self.assertFalse(
            LeavePolicy.objects.filter(name="Annual with carry").exists()
        )

        casual = self.client.post(
            url,
            {
                "name": "Casual with carry",
                "leave_type": str(self.casual.id),
                "annual_entitlement": 5,
                "carry_forward": True,
            },
            format="json",
        )
        self.assertEqual(casual.status_code, status.HTTP_201_CREATED, casual.data)
        self.assertTrue(casual.data["carry_forward"])


class EntitlementSwitchTests(APITestCase):
    def setUp(self):
        _role(RoleName.EMPLOYEE)
        self.annual = LeaveType.objects.get(code=LeaveType.Code.ANNUAL)

    def test_entitlement_is_21_until_next_leave_year_then_20(self):
        next_start = _next_leave_year_start()
        day_before = next_start - datetime.timedelta(days=1)
        self.assertEqual(self.annual.default_days, 20)
        self.assertEqual(get_annual_entitlement(self.annual, on_date=day_before), 21)
        self.assertEqual(get_annual_entitlement(self.annual, on_date=next_start), 20)

    def test_migration_leaves_current_balance_and_skips_non_21_policies(self):
        employee = _user(
            "balance-21@test.com",
            RoleName.EMPLOYEE,
            confirmation_status=ConfirmationStatus.CONFIRMED,
            confirmation_date=datetime.date(2020, 1, 1),
        )
        year = leave_year_for_date(timezone.localdate())
        balance, _ = LeaveBalance.objects.update_or_create(
            employee=employee,
            leave_type=self.annual,
            year=year,
            defaults={
                "allocated_days": Decimal("21.00"),
                "used_days": Decimal("0.00"),
                "pending_days": Decimal("0.00"),
            },
        )
        balance.allocated_days = Decimal("21.00")
        balance.save(update_fields=["allocated_days", "updated_at"])

        custom = LeavePolicy.objects.create(
            name="Annual custom 18",
            leave_type=self.annual,
            status=LeavePolicyStatus.ACTIVE,
            version=80,
            effective_from=datetime.date(2020, 1, 1),
            annual_entitlement=18,
            carry_forward=True,
        )
        schedule_annual_entitlement(django_apps, None)

        balance.refresh_from_db()
        self.assertEqual(balance.allocated_days, Decimal("21.00"))
        custom.refresh_from_db()
        self.assertEqual(custom.annual_entitlement, 18)
        self.assertFalse(
            LeavePolicy.objects.filter(
                leave_type=self.annual,
                version=custom.version + 1,
                annual_entitlement=20,
            ).exists()
        )
        self.assertFalse(custom.carry_forward)
