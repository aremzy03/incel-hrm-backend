import datetime

from django.contrib.auth import get_user_model
from django.core import mail
from django.test import override_settings
from django.urls import reverse
from django.utils import timezone
from rest_framework import status
from rest_framework.test import APITestCase

from apps.accounts.models import (
    ConfirmationStatus,
    Department,
    Role,
    RoleName,
    Team,
    Unit,
    UserRole,
    get_or_create_management_department,
)
from apps.leave.models import (
    LeaveBalance,
    LeaveRequest,
    LeaveRequestStatus,
    LeaveType,
    PublicHoliday,
)


User = get_user_model()


class LeaveApiTests(APITestCase):
    def setUp(self):
        self.password = "testpass123"
        self.current_year = timezone.now().year
        self.base_start = self._first_weekday_of_year(self.current_year + 10)
        self.base_end = self.base_start + datetime.timedelta(days=3)

        self.department = Department.objects.create(name="Engineering")
        self.hr_department, _ = Department.objects.get_or_create(
            name="Human Resources (HR)"
        )

        self.employee = self._create_user_with_roles(
            "employee@test.com", [RoleName.EMPLOYEE], department=self.department
        )
        self.supervisor = self._create_user_with_roles(
            "supervisor@test.com", [RoleName.SUPERVISOR], department=self.department
        )
        self.line_manager = self._create_user_with_roles(
            "line.manager@test.com", [RoleName.LINE_MANAGER], department=self.department
        )
        self.hr_user = self._create_user_with_roles(
            "hr@test.com", [RoleName.HR], department=self.hr_department
        )
        self.executive_director = self._create_user_with_roles(
            "ed@test.com", [RoleName.EXECUTIVE_DIRECTOR, RoleName.LINE_MANAGER], department=self.hr_department
        )

        self.unit = Unit.objects.create(
            name="Backend Unit",
            department=self.department,
            supervisor=self.supervisor,
        )
        self.department.line_manager = self.line_manager
        self.department.save(update_fields=["line_manager", "updated_at"])

        # Keep employee without a unit to force first stage = PENDING_MANAGER.
        self.employee.unit = None
        self.employee.save(update_fields=["unit", "updated_at"])

        self.leave_type, _ = LeaveType.objects.get_or_create(
            name="Annual",
            defaults={"default_days": 21},
        )
        if self.leave_type.default_days != 21:
            self.leave_type.default_days = 21
            self.leave_type.save(update_fields=["default_days", "updated_at"])
        self.balance, _ = LeaveBalance.objects.update_or_create(
            employee=self.employee,
            leave_type=self.leave_type,
            year=self.base_start.year,
            defaults={"allocated_days": 21, "used_days": 0},
        )

        self._create_public_holidays()

        self.list_url = reverse("leave-request-list")
        self.create_and_submit_url = reverse("leave-request-create-and-submit")

    def _create_user_with_roles(self, email, roles, department=None):
        user = User.objects.create_user(
            email=email,
            password=self.password,
            department=department,
            confirmation_status=ConfirmationStatus.CONFIRMED,
            confirmation_date=datetime.date(2020, 1, 1),
        )
        for role_name in roles:
            role, _ = Role.objects.get_or_create(name=role_name)
            UserRole.objects.get_or_create(user=user, role=role)
        return user

    def _first_weekday_of_year(self, year):
        date = datetime.date(year, 1, 2)
        while date.weekday() >= 5:
            date += datetime.timedelta(days=1)
        return date

    def _create_public_holidays(self):
        # Place holidays within a broad test window, but away from core request ranges.
        PublicHoliday.objects.get_or_create(
            date=self.base_start + datetime.timedelta(days=20),
            defaults={"name": "Holiday One", "is_recurring": False},
        )
        PublicHoliday.objects.get_or_create(
            date=self.base_start + datetime.timedelta(days=40),
            defaults={"name": "Holiday Two", "is_recurring": False},
        )
        PublicHoliday.objects.get_or_create(
            date=self.base_start + datetime.timedelta(days=60),
            defaults={"name": "Holiday Three", "is_recurring": False},
        )

    def _auth(self, user):
        self.client.force_authenticate(user=user)

    def _create_payload(self, start_date=None, end_date=None):
        start_date = start_date or self.base_start
        end_date = end_date or self.base_end
        return {
            "leave_type": str(self.leave_type.id),
            "start_date": start_date.isoformat(),
            "end_date": end_date.isoformat(),
            "reason": "Annual leave",
            "is_emergency": False,
            "cover_person": str(self.supervisor.id),
        }

    def _create_request(self, user, start_date=None, end_date=None, cover_person_id=None):
        self._auth(user)
        payload = self._create_payload(start_date=start_date, end_date=end_date)
        if cover_person_id is not None:
            payload["cover_person"] = cover_person_id
        return self.client.post(
            self.list_url,
            payload,
            format="json",
        )

    def _resolve_created_request_id(self, response, start_date=None, end_date=None, employee=None):
        if "id" in response.data:
            return response.data["id"]

        employee = employee or self.employee
        start_date = start_date or self.base_start
        end_date = end_date or self.base_end
        leave_request = LeaveRequest.objects.filter(
            employee=employee,
            leave_type=self.leave_type,
            start_date=start_date,
            end_date=end_date,
        ).order_by("-created_at").first()
        self.assertIsNotNone(leave_request, msg=f"Create response data: {response.data}")
        return str(leave_request.id)

    def _submit_request(self, user, request_id):
        self._auth(user)
        return self.client.post(
            reverse("leave-request-submit", args=[request_id]),
            format="json",
        )

    def _approve_request(self, user, request_id, comment="approved"):
        self._auth(user)
        return self.client.post(
            reverse("leave-request-approve", args=[request_id]),
            {"comment": comment},
            format="json",
        )

    def _reject_request(self, user, request_id, comment="rejected"):
        self._auth(user)
        return self.client.post(
            reverse("leave-request-reject", args=[request_id]),
            {"comment": comment},
            format="json",
        )

    def _cancel_request(self, user, request_id, comment="cancelled"):
        self._auth(user)
        return self.client.post(
            reverse("leave-request-cancel", args=[request_id]),
            {"comment": comment},
            format="json",
        )

    def _create_and_submit(self, start_date=None, end_date=None):
        create_resp = self._create_request(
            self.employee, start_date=start_date, end_date=end_date
        )
        self.assertEqual(create_resp.status_code, status.HTTP_201_CREATED)
        leave_request_id = self._resolve_created_request_id(
            create_resp, start_date=start_date, end_date=end_date
        )
        submit_resp = self._submit_request(self.employee, leave_request_id)
        self.assertEqual(submit_resp.status_code, status.HTTP_200_OK)
        return leave_request_id

    def _department_reminder_recipient_emails(self, employee=None):
        from apps.leave.services import get_department_leave_reminder_recipients

        employee = employee or self.employee
        return {
            user.email
            for user in get_department_leave_reminder_recipients(employee)
            if getattr(user, "email", None)
        }

    def test_employee_can_submit_leave_request(self):
        create_resp = self._create_request(self.employee)
        self.assertEqual(create_resp.status_code, status.HTTP_201_CREATED)
        leave_request_id = self._resolve_created_request_id(create_resp)

        submit_resp = self._submit_request(self.employee, leave_request_id)
        self.assertEqual(submit_resp.status_code, status.HTTP_200_OK)
        self.assertEqual(submit_resp.data["status"], LeaveRequestStatus.PENDING_MANAGER)

    def test_team_member_starts_at_team_lead(self):
        # Create team + team lead under unit; assign employee into unit+team
        team_lead = self._create_user_with_roles(
            "teamlead@test.com", [RoleName.TEAM_LEAD], department=self.department
        )
        team_lead.unit = self.unit
        team_lead.save(update_fields=["unit", "updated_at"])

        team = Team.objects.create(name="API Team", unit=self.unit, team_lead=team_lead)
        team_colleague = self._create_user_with_roles(
            "team.colleague@test.com", [RoleName.EMPLOYEE], department=self.department
        )
        team_colleague.unit = self.unit
        team_colleague.team = team
        team_colleague.save(update_fields=["unit", "team", "updated_at"])

        self.employee.unit = self.unit
        self.employee.team = team
        self.employee.save(update_fields=["unit", "team", "updated_at"])

        create_resp = self._create_request(
            self.employee,
            cover_person_id=str(team_colleague.id),
        )
        leave_request_id = self._resolve_created_request_id(create_resp)
        submit_resp = self._submit_request(self.employee, leave_request_id)
        self.assertEqual(submit_resp.status_code, status.HTTP_200_OK)
        self.assertEqual(submit_resp.data["status"], LeaveRequestStatus.PENDING_TEAM_LEAD)

    def test_line_manager_request_routes_to_management_then_hr_then_ed(self):
        # LINE_MANAGER requester should go to Management dept line manager (ED), then HR, then ED final.
        LeaveBalance.objects.update_or_create(
            employee=self.line_manager,
            leave_type=self.leave_type,
            year=self.base_start.year,
            defaults={"allocated_days": 21, "used_days": 0},
        )
        self.department.line_manager = self.line_manager
        self.department.save(update_fields=["line_manager", "updated_at"])

        mgmt = get_or_create_management_department()
        mgmt.line_manager = self.executive_director
        mgmt.save(update_fields=["line_manager", "updated_at"])

        create_resp = self._create_request(self.line_manager)
        self.assertEqual(create_resp.status_code, status.HTTP_201_CREATED, msg=f"{create_resp.data}")
        request_id = self._resolve_created_request_id(create_resp, employee=self.line_manager)
        submit_resp = self._submit_request(self.line_manager, request_id)
        self.assertEqual(submit_resp.status_code, status.HTTP_200_OK)
        self.assertEqual(submit_resp.data["status"], LeaveRequestStatus.PENDING_MANAGER)

        # ED approves as management dept line manager (LINE_MANAGER stage)
        manager_approve = self._approve_request(self.executive_director, request_id)
        self.assertEqual(manager_approve.status_code, status.HTTP_200_OK)
        self.assertEqual(manager_approve.data["status"], LeaveRequestStatus.PENDING_HR)

        # HR approves
        hr_approve = self._approve_request(self.hr_user, request_id)
        self.assertEqual(hr_approve.status_code, status.HTTP_200_OK)
        self.assertEqual(hr_approve.data["status"], LeaveRequestStatus.PENDING_ED)

        # ED final approves (2nd approval by ED)
        ed_approve = self._approve_request(self.executive_director, request_id)
        self.assertEqual(ed_approve.status_code, status.HTTP_200_OK)
        self.assertEqual(ed_approve.data["status"], LeaveRequestStatus.APPROVED)

    def test_hr_request_goes_to_manager_then_ed(self):
        # HR requester: manager approval should jump directly to ED (skipping HR stage)
        # Ensure HR department has a line manager
        hr_line_manager = self._create_user_with_roles(
            "hr.lm@test.com", [RoleName.LINE_MANAGER], department=self.hr_department
        )
        hr_cover = self._create_user_with_roles(
            "hr.cover@test.com", [RoleName.EMPLOYEE], department=self.hr_department
        )
        self.hr_department.line_manager = hr_line_manager
        self.hr_department.save(update_fields=["line_manager", "updated_at"])

        LeaveBalance.objects.update_or_create(
            employee=self.hr_user,
            leave_type=self.leave_type,
            year=self.base_start.year,
            defaults={"allocated_days": 21, "used_days": 0},
        )

        self._auth(self.hr_user)
        payload = self._create_payload()
        payload["cover_person"] = str(hr_cover.id)
        create_resp = self.client.post(self.list_url, payload, format="json")
        self.assertEqual(create_resp.status_code, status.HTTP_201_CREATED, msg=f"{create_resp.data}")
        request_id = self._resolve_created_request_id(create_resp, employee=self.hr_user)

        submit_resp = self._submit_request(self.hr_user, request_id)
        self.assertEqual(submit_resp.status_code, status.HTTP_200_OK)
        self.assertEqual(submit_resp.data["status"], LeaveRequestStatus.PENDING_MANAGER)

        manager_approve = self._approve_request(hr_line_manager, request_id)
        self.assertEqual(manager_approve.status_code, status.HTTP_200_OK)
        self.assertEqual(manager_approve.data["status"], LeaveRequestStatus.PENDING_ED)

    def test_balance_validation_rejects_excess(self):
        self.balance.used_days = 20
        self.balance.save(update_fields=["used_days", "updated_at"])

        start_date = self.base_start + datetime.timedelta(days=5)
        end_date = start_date + datetime.timedelta(days=5)
        response = self._create_request(
            self.employee, start_date=start_date, end_date=end_date
        )

        self.assertEqual(response.status_code, status.HTTP_400_BAD_REQUEST)
        self.assertIn("leave_balance", response.data)
        self.assertIn("Insufficient", str(response.data["leave_balance"]))
        self.assertIn("available", str(response.data["leave_balance"]).lower())

    def test_full_approval_chain(self):
        leave_request_id = self._create_and_submit()

        manager_approve = self._approve_request(self.line_manager, leave_request_id)
        self.assertEqual(manager_approve.status_code, status.HTTP_200_OK)
        self.assertEqual(manager_approve.data["status"], LeaveRequestStatus.PENDING_HR)

        hr_approve = self._approve_request(self.hr_user, leave_request_id)
        self.assertEqual(hr_approve.status_code, status.HTTP_200_OK)
        self.assertEqual(hr_approve.data["status"], LeaveRequestStatus.PENDING_ED)

        ed_approve = self._approve_request(self.executive_director, leave_request_id)
        self.assertEqual(ed_approve.status_code, status.HTTP_200_OK)
        self.assertEqual(ed_approve.data["status"], LeaveRequestStatus.APPROVED)

        leave_request = LeaveRequest.objects.get(id=leave_request_id)
        self.balance.refresh_from_db()
        self.assertEqual(self.balance.used_days, leave_request.total_working_days)

    def test_rejection_ends_chain(self):
        leave_request_id = self._create_and_submit()

        manager_approve = self._approve_request(self.line_manager, leave_request_id)
        self.assertEqual(manager_approve.status_code, status.HTTP_200_OK)
        self.assertEqual(manager_approve.data["status"], LeaveRequestStatus.PENDING_HR)

        hr_reject = self._reject_request(self.hr_user, leave_request_id, comment="No cover")
        self.assertEqual(hr_reject.status_code, status.HTTP_200_OK)
        self.assertEqual(hr_reject.data["status"], LeaveRequestStatus.REJECTED)

        ed_attempt = self._approve_request(self.executive_director, leave_request_id)
        self.assertIn(
            ed_attempt.status_code,
            (status.HTTP_400_BAD_REQUEST, status.HTTP_403_FORBIDDEN),
        )

        leave_request = LeaveRequest.objects.get(id=leave_request_id)
        self.assertEqual(leave_request.status, LeaveRequestStatus.REJECTED)

    def test_employee_cannot_approve(self):
        leave_request_id = self._create_and_submit()

        response = self._approve_request(self.employee, leave_request_id)
        self.assertEqual(response.status_code, status.HTTP_403_FORBIDDEN)

    def test_overlapping_leave_blocked(self):
        # Create and submit, then fully approve so it's APPROVED (only approved blocks overlaps now).
        leave_request_id = self._create_and_submit()
        self._approve_request(self.line_manager, leave_request_id)
        self._approve_request(self.hr_user, leave_request_id)
        self._approve_request(self.executive_director, leave_request_id)

        overlapping_start = self.base_start + datetime.timedelta(days=1)
        overlapping_end = self.base_end + datetime.timedelta(days=1)
        overlap_resp = self._create_request(
            self.employee,
            start_date=overlapping_start,
            end_date=overlapping_end,
        )
        self.assertEqual(overlap_resp.status_code, status.HTTP_400_BAD_REQUEST)
        self.assertIn("leave_request", overlap_resp.data)
        self.assertIn("different date range", str(overlap_resp.data["leave_request"]).lower())

    def test_cancel_by_employee(self):
        create_resp = self._create_request(self.employee)
        self.assertEqual(create_resp.status_code, status.HTTP_201_CREATED)
        leave_request_id = self._resolve_created_request_id(create_resp)

        cancel_resp = self._cancel_request(self.employee, leave_request_id)
        self.assertEqual(cancel_resp.status_code, status.HTTP_200_OK)
        self.assertEqual(cancel_resp.data["status"], LeaveRequestStatus.CANCELLED)

    def test_cancel_by_hr_any_stage(self):
        leave_request_id = self._create_and_submit()
        self._approve_request(self.line_manager, leave_request_id)
        self._approve_request(self.hr_user, leave_request_id)

        leave_request = LeaveRequest.objects.get(id=leave_request_id)
        self.assertEqual(leave_request.status, LeaveRequestStatus.PENDING_ED)

        cancel_resp = self._cancel_request(self.hr_user, leave_request_id)
        self.assertEqual(cancel_resp.status_code, status.HTTP_200_OK)
        self.assertEqual(cancel_resp.data["status"], LeaveRequestStatus.CANCELLED)

    @override_settings(
        CELERY_TASK_ALWAYS_EAGER=True,
        EMAIL_BACKEND="django.core.mail.backends.locmem.EmailBackend",
        FRONTEND_BASE_URL="http://localhost:3000",
    )
    def test_submit_sends_email_only_to_current_stage_approver(self):
        mail.outbox.clear()

        create_resp = self._create_request(self.employee)
        leave_request_id = self._resolve_created_request_id(create_resp)
        with self.captureOnCommitCallbacks(execute=True):
            submit_resp = self._submit_request(self.employee, leave_request_id)
        self.assertEqual(submit_resp.status_code, status.HTTP_200_OK)
        self.assertEqual(submit_resp.data["status"], LeaveRequestStatus.PENDING_MANAGER)

        self.assertEqual(len(mail.outbox), 1)
        self.assertEqual(mail.outbox[0].to, [self.line_manager.email])
        self.assertTrue(
            getattr(mail.outbox[0], "alternatives", None),
            msg="Expected multipart email with HTML alternative.",
        )

    @override_settings(
        CELERY_TASK_ALWAYS_EAGER=True,
        EMAIL_BACKEND="django.core.mail.backends.locmem.EmailBackend",
        FRONTEND_BASE_URL="http://localhost:3000",
    )
    def test_team_lead_stage_emails_team_lead_not_manager(self):
        mail.outbox.clear()

        team_lead = self._create_user_with_roles(
            "teamlead.notify@test.com", [RoleName.TEAM_LEAD], department=self.department
        )
        team_lead.unit = self.unit
        team_lead.save(update_fields=["unit", "updated_at"])

        team = Team.objects.create(name="Notify Team", unit=self.unit, team_lead=team_lead)
        team_colleague = self._create_user_with_roles(
            "team.colleague.notify@test.com", [RoleName.EMPLOYEE], department=self.department
        )
        team_colleague.unit = self.unit
        team_colleague.team = team
        team_colleague.save(update_fields=["unit", "team", "updated_at"])

        self.employee.unit = self.unit
        self.employee.team = team
        self.employee.save(update_fields=["unit", "team", "updated_at"])

        create_resp = self._create_request(
            self.employee,
            cover_person_id=str(team_colleague.id),
        )
        leave_request_id = self._resolve_created_request_id(create_resp)
        with self.captureOnCommitCallbacks(execute=True):
            submit_resp = self._submit_request(self.employee, leave_request_id)
        self.assertEqual(submit_resp.status_code, status.HTTP_200_OK)
        self.assertEqual(submit_resp.data["status"], LeaveRequestStatus.PENDING_TEAM_LEAD)

        self.assertEqual(len(mail.outbox), 1)
        self.assertEqual(mail.outbox[0].to, [team_lead.email])

    @override_settings(
        CELERY_TASK_ALWAYS_EAGER=True,
        EMAIL_BACKEND="django.core.mail.backends.locmem.EmailBackend",
        FRONTEND_BASE_URL="http://localhost:3000",
    )
    def test_emails_sent_at_each_stage_and_final_decision(self):
        mail.outbox.clear()

        with self.captureOnCommitCallbacks(execute=True):
            leave_request_id = self._create_and_submit()
        self.assertEqual(len(mail.outbox), 1)
        self.assertEqual(mail.outbox[0].to, [self.line_manager.email])

        with self.captureOnCommitCallbacks(execute=True):
            manager_approve = self._approve_request(self.line_manager, leave_request_id)
        self.assertEqual(manager_approve.status_code, status.HTTP_200_OK)
        self.assertEqual(manager_approve.data["status"], LeaveRequestStatus.PENDING_HR)
        self.assertEqual(len(mail.outbox), 2)
        self.assertEqual(mail.outbox[1].to, [self.hr_user.email])

        with self.captureOnCommitCallbacks(execute=True):
            hr_approve = self._approve_request(self.hr_user, leave_request_id)
        self.assertEqual(hr_approve.status_code, status.HTTP_200_OK)
        self.assertEqual(hr_approve.data["status"], LeaveRequestStatus.PENDING_ED)
        self.assertEqual(len(mail.outbox), 3)
        self.assertEqual(mail.outbox[2].to, [self.executive_director.email])

        with self.captureOnCommitCallbacks(execute=True):
            ed_approve = self._approve_request(self.executive_director, leave_request_id)
        self.assertEqual(ed_approve.status_code, status.HTTP_200_OK)
        self.assertEqual(ed_approve.data["status"], LeaveRequestStatus.APPROVED)
        # Final approval: applicant decision + reliever assignment (cover_person set in create payload)
        self.assertEqual(len(mail.outbox), 5)
        self.assertEqual(mail.outbox[3].to, [self.employee.email])
        self.assertEqual(mail.outbox[4].to, [self.supervisor.email])
        self.assertIn("reliever", mail.outbox[4].subject.lower())

    @override_settings(
        CELERY_TASK_ALWAYS_EAGER=True,
        EMAIL_BACKEND="django.core.mail.backends.locmem.EmailBackend",
        FRONTEND_BASE_URL="http://localhost:3000",
    )
    def test_final_approval_notifies_reliever(self):
        mail.outbox.clear()
        colleague = self._create_user_with_roles(
            "colleague.reliever@test.com",
            [RoleName.EMPLOYEE],
            department=self.department,
        )

        create_resp = self._create_request(
            self.employee,
            cover_person_id=str(colleague.id),
        )
        leave_request_id = self._resolve_created_request_id(create_resp)
        with self.captureOnCommitCallbacks(execute=True):
            self._submit_request(self.employee, leave_request_id)
            self._approve_request(self.line_manager, leave_request_id)
            self._approve_request(self.hr_user, leave_request_id)
            ed_approve = self._approve_request(self.executive_director, leave_request_id)

        self.assertEqual(ed_approve.status_code, status.HTTP_200_OK)
        self.assertEqual(ed_approve.data["status"], LeaveRequestStatus.APPROVED)

        reliever_mails = [m for m in mail.outbox if m.to == [colleague.email]]
        self.assertEqual(len(reliever_mails), 1)
        self.assertIn("reliever", reliever_mails[0].subject.lower())
        self.assertIn("2036", reliever_mails[0].body)
        self.assertIn("Annual", reliever_mails[0].body)

    @override_settings(
        CELERY_TASK_ALWAYS_EAGER=True,
        EMAIL_BACKEND="django.core.mail.backends.locmem.EmailBackend",
        FRONTEND_BASE_URL="http://localhost:3000",
    )
    def test_department_reminder_sent_when_start_is_tomorrow(self):
        from apps.leave.tasks import notify_upcoming_approved_leaves

        mail.outbox.clear()
        colleague = self._create_user_with_roles(
            "dept.colleague@test.com",
            [RoleName.EMPLOYEE],
            department=self.department,
        )
        # Use calendar tomorrow (even if weekend) so the ~24h reminder window matches.
        tomorrow = timezone.localdate() + datetime.timedelta(days=1)
        end = tomorrow + datetime.timedelta(days=5)

        LeaveBalance.objects.update_or_create(
            employee=self.employee,
            leave_type=self.leave_type,
            year=tomorrow.year,
            defaults={"allocated_days": 21, "used_days": 0},
        )

        create_resp = self._create_request(
            self.employee,
            start_date=tomorrow,
            end_date=end,
            cover_person_id=str(colleague.id),
        )
        self.assertEqual(create_resp.status_code, status.HTTP_201_CREATED, msg=create_resp.data)
        leave_request_id = self._resolve_created_request_id(
            create_resp, start_date=tomorrow, end_date=end
        )
        with self.captureOnCommitCallbacks(execute=True):
            self._submit_request(self.employee, leave_request_id)
            self._approve_request(self.line_manager, leave_request_id)
            self._approve_request(self.hr_user, leave_request_id)
            ed_approve = self._approve_request(self.executive_director, leave_request_id)

        self.assertEqual(ed_approve.status_code, status.HTTP_200_OK)

        # One email per recipient so each person gets their own action link.
        department_mails = [
            m for m in mail.outbox if "Upcoming leave" in m.subject
        ]
        expected = self._department_reminder_recipient_emails()
        self.assertEqual(len(department_mails), len(expected))
        self.assertTrue(all(len(m.to) == 1 for m in department_mails))
        recipients = {m.to[0] for m in department_mails}
        self.assertEqual(recipients, expected)
        self.assertIn(colleague.email, recipients)
        self.assertIn(self.supervisor.email, recipients)
        self.assertIn(self.line_manager.email, recipients)
        self.assertIn(self.hr_user.email, recipients)
        self.assertIn(self.executive_director.email, recipients)
        self.assertNotIn(self.employee.email, recipients)

        leave_request = LeaveRequest.objects.get(id=leave_request_id)
        self.assertIsNotNone(leave_request.department_reminder_sent_at)

        # Beat task must be idempotent — no second send.
        mail.outbox.clear()
        sent_count = notify_upcoming_approved_leaves()
        self.assertEqual(sent_count, 0)
        self.assertEqual(len(mail.outbox), 0)

    @override_settings(
        CELERY_TASK_ALWAYS_EAGER=True,
        EMAIL_BACKEND="django.core.mail.backends.locmem.EmailBackend",
        FRONTEND_BASE_URL="http://localhost:3000",
    )
    def test_upcoming_beat_sends_department_reminder_for_tomorrow_start(self):
        from apps.leave.tasks import notify_upcoming_approved_leaves

        mail.outbox.clear()
        tomorrow = timezone.localdate() + datetime.timedelta(days=1)
        end = tomorrow + datetime.timedelta(days=5)

        LeaveBalance.objects.update_or_create(
            employee=self.employee,
            leave_type=self.leave_type,
            year=tomorrow.year,
            defaults={"allocated_days": 21, "used_days": 0},
        )

        # Approve with a far-future start first, then move start_date to tomorrow
        # so the immediate-on-approve path does not fire.
        with self.captureOnCommitCallbacks(execute=True):
            leave_request_id = self._create_and_submit()
            self._approve_request(self.line_manager, leave_request_id)
            self._approve_request(self.hr_user, leave_request_id)
            self._approve_request(self.executive_director, leave_request_id)

        leave_request = LeaveRequest.objects.get(id=leave_request_id)
        self.assertEqual(leave_request.status, LeaveRequestStatus.APPROVED)
        leave_request.start_date = tomorrow
        leave_request.end_date = end
        leave_request.department_reminder_sent_at = None
        leave_request.save()

        mail.outbox.clear()
        sent_count = notify_upcoming_approved_leaves()
        expected = self._department_reminder_recipient_emails()
        self.assertEqual(sent_count, 1)
        self.assertEqual(len(mail.outbox), len(expected))
        self.assertTrue(all(len(m.to) == 1 for m in mail.outbox))
        self.assertEqual({m.to[0] for m in mail.outbox}, expected)
        self.assertTrue(all("Upcoming leave" in m.subject for m in mail.outbox))
        leave_request.refresh_from_db()
        self.assertIsNotNone(leave_request.department_reminder_sent_at)

    @override_settings(
        CELERY_TASK_ALWAYS_EAGER=True,
        EMAIL_BACKEND="django.core.mail.backends.locmem.EmailBackend",
        FRONTEND_BASE_URL="http://localhost:3000",
    )
    def test_rejection_sends_decision_only_to_requester(self):
        mail.outbox.clear()

        with self.captureOnCommitCallbacks(execute=True):
            leave_request_id = self._create_and_submit()
        self.assertEqual(len(mail.outbox), 1)  # manager action required

        with self.captureOnCommitCallbacks(execute=True):
            manager_approve = self._approve_request(self.line_manager, leave_request_id)
        self.assertEqual(manager_approve.status_code, status.HTTP_200_OK)
        self.assertEqual(manager_approve.data["status"], LeaveRequestStatus.PENDING_HR)
        self.assertEqual(len(mail.outbox), 2)  # HR action required

        with self.captureOnCommitCallbacks(execute=True):
            hr_reject = self._reject_request(self.hr_user, leave_request_id, comment="No cover")
        self.assertEqual(hr_reject.status_code, status.HTTP_200_OK)
        self.assertEqual(hr_reject.data["status"], LeaveRequestStatus.REJECTED)
        self.assertEqual(len(mail.outbox), 3)  # requester decision
        self.assertEqual(mail.outbox[2].to, [self.employee.email])

    def _result_ids(self, response):
        self.assertEqual(response.status_code, status.HTTP_200_OK)
        data = response.data
        if isinstance(data, dict) and "results" in data:
            data = data["results"]
        return {str(item["id"]) for item in data}

    def test_list_search_matches_name_or_email_not_reason_or_hidden(self):
        """?search= matches employee name/email across pages, not reason or hidden rows."""
        from django.conf import settings

        page_size = settings.REST_FRAMEWORK["PAGE_SIZE"]
        now = timezone.now()
        other_department = Department.objects.create(name="Search Other Department")

        target = self._create_user_with_roles(
            "zara.quill@test.com",
            [RoleName.EMPLOYEE],
            department=self.department,
        )
        target.first_name = "Zara"
        target.last_name = "Quill"
        target.save(update_fields=["first_name", "last_name", "updated_at"])

        reason_owner = self._create_user_with_roles(
            "reason.only@test.com",
            [RoleName.EMPLOYEE],
            department=self.department,
        )
        reason_owner.first_name = "Reason"
        reason_owner.last_name = "Only"
        reason_owner.save(update_fields=["first_name", "last_name", "updated_at"])

        hidden = self._create_user_with_roles(
            "nora.secret@other.test",
            [RoleName.EMPLOYEE],
            department=other_department,
        )
        hidden.first_name = "Nora"
        hidden.last_name = "Secret"
        hidden.save(update_fields=["first_name", "last_name", "updated_at"])

        draft_owner = self._create_user_with_roles(
            "drafty.unseen@test.com",
            [RoleName.EMPLOYEE],
            department=self.department,
        )
        draft_owner.first_name = "Drafty"
        draft_owner.last_name = "Unseen"
        draft_owner.save(update_fields=["first_name", "last_name", "updated_at"])

        def build_request(employee, *, created_at, status_value, reason="", day_offset=0):
            start = self.base_start + datetime.timedelta(days=day_offset)
            return LeaveRequest(
                employee=employee,
                leave_type=self.leave_type,
                start_date=start,
                end_date=start + datetime.timedelta(days=1),
                status=status_value,
                total_working_days=1,
                reason=reason,
                created_at=created_at,
                updated_at=created_at,
            )

        # Oldest approved row: a full newer page must hide it from page 1.
        target_stamp = now - datetime.timedelta(days=page_size + 5)
        rows = [
            build_request(
                target,
                created_at=target_stamp,
                status_value=LeaveRequestStatus.APPROVED,
                reason="Family visit",
                day_offset=0,
            ),
            build_request(
                reason_owner,
                created_at=now - datetime.timedelta(days=2),
                status_value=LeaveRequestStatus.APPROVED,
                reason="xylophoneholiday mention of Zara Quill",
                day_offset=3,
            ),
            build_request(
                hidden,
                created_at=now - datetime.timedelta(days=1),
                status_value=LeaveRequestStatus.APPROVED,
                reason="Other department",
                day_offset=5,
            ),
            build_request(
                draft_owner,
                created_at=now,
                status_value=LeaveRequestStatus.DRAFT,
                reason="Still a draft",
                day_offset=7,
            ),
        ]
        fillers = []
        for index in range(page_size):
            filler = User.objects.create_user(
                email=f"filler{index}@search-filler.test",
                password=self.password,
                first_name=f"Filler{index}",
                last_name="Person",
                department=self.department,
            )
            fillers.append(filler)
            rows.append(
                build_request(
                    filler,
                    created_at=now - datetime.timedelta(minutes=page_size - index),
                    status_value=LeaveRequestStatus.APPROVED,
                    reason="Filler annual leave",
                    day_offset=10 + index,
                )
            )

        LeaveRequest.objects.bulk_create(rows)
        target_id = str(LeaveRequest.objects.get(employee=target).id)
        reason_id = str(LeaveRequest.objects.get(employee=reason_owner).id)
        hidden_id = str(LeaveRequest.objects.get(employee=hidden).id)
        draft_id = str(LeaveRequest.objects.get(employee=draft_owner).id)

        self._auth(self.hr_user)
        page_one = self.client.get(self.list_url)
        page_one_ids = self._result_ids(page_one)
        self.assertGreater(page_one.data["count"], page_size)
        self.assertEqual(len(page_one_ids), page_size)
        self.assertNotIn(target_id, page_one_ids)

        unfiltered_count = page_one.data["count"]
        blank_search = self.client.get(self.list_url, {"search": "   "})
        self.assertEqual(blank_search.data["count"], unfiltered_count)

        by_last_name = self._result_ids(self.client.get(self.list_url, {"search": "Quill"}))
        self.assertIn(target_id, by_last_name)
        self.assertNotIn(reason_id, by_last_name)

        by_full_name = self._result_ids(
            self.client.get(self.list_url, {"search": "  Zara   Quill  "})
        )
        self.assertEqual(by_full_name, {target_id})

        by_email = self._result_ids(
            self.client.get(self.list_url, {"search": "zara.quill@"})
        )
        self.assertEqual(by_email, {target_id})

        by_reason = self._result_ids(
            self.client.get(self.list_url, {"search": "xylophoneholiday"})
        )
        self.assertEqual(by_reason, set())

        # Caller cannot already see the other department's request or someone else's draft.
        self._auth(self.employee)
        employee_hidden = self._result_ids(
            self.client.get(self.list_url, {"search": "Nora Secret"})
        )
        self.assertNotIn(hidden_id, employee_hidden)
        employee_draft = self._result_ids(
            self.client.get(self.list_url, {"search": "Drafty"})
        )
        self.assertNotIn(draft_id, employee_draft)

        self._auth(self.hr_user)
        hr_hidden = self._result_ids(
            self.client.get(self.list_url, {"search": "Nora Secret"})
        )
        self.assertEqual(hr_hidden, {hidden_id})
        hr_draft = self._result_ids(self.client.get(self.list_url, {"search": "Drafty"}))
        self.assertNotIn(draft_id, hr_draft)
