"""Personnel confirmation date is required for Confirmed, without changing loans."""

from django.contrib.auth import get_user_model
from django.urls import reverse
from rest_framework import status
from rest_framework.test import APITestCase

from apps.accounts.models import ConfirmationStatus, Department, Role, RoleName, UserRole
from apps.loan.services import LoanEligibilityService

User = get_user_model()


def _role(name):
    role, _ = Role.objects.get_or_create(name=name, defaults={"description": name})
    return role


class PersonnelConfirmationDateTests(APITestCase):
    def setUp(self):
        _role(RoleName.EMPLOYEE)
        _role(RoleName.HR)
        hr_dept, _ = Department.objects.get_or_create(name="Human Resources (HR)")
        sales, _ = Department.objects.get_or_create(name="Sales Confirmation")
        self.hr = User.objects.create_user(
            email="hr-confirm-date@test.com",
            password="testpass123",
            department=hr_dept,
        )
        UserRole.objects.get_or_create(user=self.hr, role=_role(RoleName.HR))
        self.employee = User.objects.create_user(
            email="staff-confirm-date@test.com",
            password="testpass123",
            department=sales,
            confirmation_status=ConfirmationStatus.PENDING,
        )
        self.url = reverse("user-personnel-detail", kwargs={"user_id": str(self.employee.id)})

    def test_hr_cannot_save_confirmed_without_a_date(self):
        self.client.force_authenticate(self.hr)
        missing = self.client.patch(
            self.url,
            {"confirmation_status": ConfirmationStatus.CONFIRMED},
            format="json",
        )
        self.assertEqual(missing.status_code, status.HTTP_400_BAD_REQUEST)
        self.assertIn("confirmation_date", missing.data)
        self.assertIn("confirmation date", str(missing.data).lower())

        empty = self.client.patch(
            self.url,
            {
                "confirmation_status": ConfirmationStatus.CONFIRMED,
                "confirmation_date": None,
            },
            format="json",
        )
        self.assertEqual(empty.status_code, status.HTTP_400_BAD_REQUEST)
        self.assertIn("confirmation_date", empty.data)

        self.employee.refresh_from_db()
        self.assertEqual(self.employee.confirmation_status, ConfirmationStatus.PENDING)
        self.assertIsNone(self.employee.confirmation_date)
        self.assertFalse(self.employee.is_confirmed)

    def test_confirmed_without_a_date_stays_loan_eligible(self):
        """Existing Confirmed rows with no date keep User.is_confirmed for loans."""
        confirmed = User.objects.create_user(
            email="loan-confirmed-no-date@test.com",
            password="testpass123",
            confirmation_status=ConfirmationStatus.CONFIRMED,
        )
        self.assertIsNone(confirmed.confirmation_date)
        self.assertTrue(confirmed.is_confirmed)
        LoanEligibilityService.check_eligibility(confirmed)

        pending = User.objects.create_user(
            email="loan-pending@test.com",
            password="testpass123",
            confirmation_status=ConfirmationStatus.PENDING,
        )
        self.assertFalse(pending.is_confirmed)
