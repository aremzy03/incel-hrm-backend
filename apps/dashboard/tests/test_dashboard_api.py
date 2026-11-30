import datetime
import uuid
from decimal import Decimal

from django.contrib.auth import get_user_model
from django.test import TestCase
from django.urls import reverse
from django.utils import timezone
from rest_framework import status
from rest_framework.test import APIClient

from apps.accounts.models import (
    Department,
    DepartmentMembership,
    Role,
    RoleName,
    Team,
    Unit,
    UserRole,
)
from apps.leave.models import LeaveBalance, LeaveRequest, LeaveRequestStatus, LeaveType

User = get_user_model()


def make_department(name):
    department, _ = Department.objects.get_or_create(name=name)
    return department


def make_unit(department, name):
    unit, _ = Unit.objects.get_or_create(department=department, name=name)
    return unit


def make_user(email, *, roles, department=None, unit=None, first_name="", last_name=""):
    user = User.objects.create_user(
        email=email,
        password="testpass123",
        first_name=first_name,
        last_name=last_name,
    )
    if unit is not None:
        user.unit = unit
        user.department = unit.department
        user.save(update_fields=["unit", "department", "updated_at"])
    elif department is not None:
        user.department = department
        user.save(update_fields=["department", "updated_at"])
    for role_name in roles:
        role, _ = Role.objects.get_or_create(name=role_name)
        UserRole.objects.get_or_create(user=user, role=role)
    return user


def make_leave_type():
    leave_type, _ = LeaveType.objects.get_or_create(
        name="Annual",
        defaults={"default_days": 21},
    )
    return leave_type


def make_request(employee, leave_type, *, status, when=None, start=None, end=None):
    when = when or timezone.now()
    start = start or datetime.date(2031, 3, 2)
    end = end or start + datetime.timedelta(days=2)
    return LeaveRequest.objects.create(
        id=uuid.uuid4(),
        employee=employee,
        leave_type=leave_type,
        start_date=start,
        end_date=end,
        status=status,
        total_working_days=Decimal("3.00"),
        stage_entered_at=when,
    )


class DashboardApiTests(TestCase):
    def setUp(self):
        self.client = APIClient()
        self.url = reverse("dashboard")
        self.leave_type = make_leave_type()
        self.dept_a = make_department("Engineering")
        self.dept_b = make_department("Finance")
        self.employee = make_user(
            "employee.dash@test.com",
            roles=[RoleName.EMPLOYEE],
            department=self.dept_a,
            first_name="Ada",
            last_name="Okoye",
        )
        self.other = make_user(
            "other.dash@test.com",
            roles=[RoleName.EMPLOYEE],
            department=self.dept_b,
            first_name="Bola",
            last_name="Ade",
        )
        self.hr = make_user(
            "hr.dash@test.com",
            roles=[RoleName.HR],
            department=make_department("Human Resources (HR)"),
            first_name="Chioma",
            last_name="Nwosu",
        )
        self.md = make_user(
            "md.dash@test.com",
            roles=[RoleName.MANAGING_DIRECTOR],
            first_name="Emeka",
            last_name="Obi",
        )

    def test_unauthenticated_is_rejected(self):
        response = self.client.get(self.url)
        self.assertEqual(response.status_code, status.HTTP_401_UNAUTHORIZED)

    def test_employee_sees_own_pending_leave_and_not_another_departments_queue(self):
        own = make_request(
            self.employee,
            self.leave_type,
            status=LeaveRequestStatus.PENDING_MANAGER,
        )
        other = make_request(
            self.other,
            self.leave_type,
            status=LeaveRequestStatus.PENDING_HR,
        )
        balance, _ = LeaveBalance.objects.update_or_create(
            employee=self.employee,
            leave_type=self.leave_type,
            year=timezone.localdate().year,
            defaults={
                "allocated_days": Decimal("21.00"),
                "used_days": Decimal("1.00"),
                "pending_days": Decimal("2.00"),
            },
        )
        LeaveBalance.objects.filter(employee=self.employee).exclude(pk=balance.pk).delete()

        self.client.force_authenticate(self.employee)
        response = self.client.get(self.url)

        self.assertEqual(response.status_code, status.HTTP_200_OK)
        self.assertEqual(response.data["leave"]["pending_count"], 1)
        self.assertEqual(response.data["leave"]["available_days"], "18.00")
        self.assertIsNone(response.data["leave"]["queue_count"])
        self.assertEqual(response.data["leave"]["out_today_count"], 0)
        self.assertEqual(response.data["out_of_office"]["scope"], "department")
        self.assertEqual(response.data["out_of_office"]["scope_label"], "Engineering")
        self.assertEqual(response.data["out_of_office"]["people"], [])
        self.assertIsNone(response.data["appraisals"]["team_or_org_count"])
        action_ids = {row["id"] for row in response.data["actions"]}
        self.assertNotIn(str(other.id), action_ids)
        self.assertNotIn(str(own.id), action_ids)
        self.assertNotIn(str(other.id), str(response.data))
        labels = [item["label"] for item in response.data["quick_actions"]]
        self.assertEqual(labels, ["Request leave", "Apply for a loan"])

    def test_pending_count_is_not_limited_to_the_first_page(self):
        now = timezone.now()
        LeaveRequest.objects.bulk_create(
            [
                LeaveRequest(
                    id=uuid.uuid4(),
                    employee=self.employee,
                    leave_type=self.leave_type,
                    start_date=datetime.date(2031, 4, 6),
                    end_date=datetime.date(2031, 4, 8),
                    status=LeaveRequestStatus.PENDING_SUPERVISOR,
                    total_working_days=Decimal("3.00"),
                    stage_entered_at=now,
                    created_at=now,
                    updated_at=now,
                )
                for _ in range(21)
            ]
        )

        self.client.force_authenticate(self.employee)
        response = self.client.get(self.url)

        self.assertEqual(response.status_code, status.HTTP_200_OK)
        self.assertEqual(response.data["leave"]["pending_count"], 21)

    def test_approver_sees_only_the_stage_that_belongs_to_them(self):
        now = timezone.now()
        newest_hr = None
        oldest_hr = None
        for offset in range(11):
            row = make_request(
                self.other,
                self.leave_type,
                status=LeaveRequestStatus.PENDING_HR,
                when=now - datetime.timedelta(hours=offset),
            )
            if offset == 0:
                newest_hr = row
            if offset == 10:
                oldest_hr = row
        ed_request = make_request(
            self.employee,
            self.leave_type,
            status=LeaveRequestStatus.PENDING_ED,
            when=now + datetime.timedelta(hours=2),
        )

        self.client.force_authenticate(self.hr)
        response = self.client.get(self.url)

        self.assertEqual(response.status_code, status.HTTP_200_OK)
        self.assertEqual(response.data["leave"]["queue_count"], 11)
        actions = response.data["actions"]
        self.assertEqual(len(actions), 10)
        self.assertTrue(all(row["module"] == "leave" for row in actions))
        action_ids = [row["id"] for row in actions]
        self.assertIn(str(newest_hr.id), action_ids)
        self.assertNotIn(str(oldest_hr.id), action_ids)
        self.assertNotIn(str(ed_request.id), action_ids)
        self.assertEqual(actions[0]["href"], f"/leave/requests/{newest_hr.id}")
        self.assertEqual(actions[0]["title"], "Bola Ade")
        labels = [item["label"] for item in response.data["quick_actions"]]
        self.assertIn("Review leave", labels)
        self.assertNotIn("Review loans", labels)

    def test_managing_director_has_no_leave_approval_queue(self):
        pending_ed = make_request(
            self.employee,
            self.leave_type,
            status=LeaveRequestStatus.PENDING_ED,
        )

        self.client.force_authenticate(self.md)
        response = self.client.get(self.url)

        self.assertEqual(response.status_code, status.HTTP_200_OK)
        self.assertIsNone(response.data["leave"]["queue_count"])
        self.assertEqual(response.data["leave"]["pending_count"], 0)
        self.assertEqual(response.data["leave"]["out_today_count"], 0)
        self.assertEqual(response.data["out_of_office"]["scope"], "company")
        self.assertEqual(response.data["appraisals"]["team_or_org_label"], "Management decision")
        self.assertEqual(response.data["appraisals"]["team_or_org_count"], 0)
        self.assertEqual(response.data["actions"], [])
        self.assertNotIn(str(pending_ed.id), str(response.data))
        labels = [item["label"] for item in response.data["quick_actions"]]
        self.assertEqual(labels, ["Request leave", "Apply for a loan"])
        self.assertIsNotNone(response.data["loans"]["queue_count"])
        self.assertEqual(response.data["loans"]["queue_count"], 0)

    def test_out_of_office_follows_unit_department_and_company(self):
        today = timezone.localdate()
        design = make_unit(self.dept_a, "Design")
        platform = make_unit(self.dept_a, "Platform")
        colleague = make_user(
            "colleague.dash@test.com",
            roles=[RoleName.EMPLOYEE],
            unit=design,
            first_name="Ngozi",
            last_name="Eze",
        )
        other_unit = make_user(
            "otherunit.dash@test.com",
            roles=[RoleName.EMPLOYEE],
            unit=platform,
            first_name="Tunde",
            last_name="Bello",
        )
        make_request(
            colleague,
            self.leave_type,
            status=LeaveRequestStatus.APPROVED,
            start=today - datetime.timedelta(days=1),
            end=today + datetime.timedelta(days=2),
        )
        later = make_request(
            colleague,
            self.leave_type,
            status=LeaveRequestStatus.APPROVED,
            start=today,
            end=today + datetime.timedelta(days=5),
        )
        make_request(
            other_unit,
            self.leave_type,
            status=LeaveRequestStatus.APPROVED,
            start=today,
            end=today,
        )
        make_request(
            colleague,
            self.leave_type,
            status=LeaveRequestStatus.PENDING_MANAGER,
            start=today,
            end=today,
        )
        make_request(
            other_unit,
            self.leave_type,
            status=LeaveRequestStatus.APPROVED,
            start=today + datetime.timedelta(days=3),
            end=today + datetime.timedelta(days=4),
        )

        in_unit = make_user(
            "inunit.dash@test.com",
            roles=[RoleName.EMPLOYEE],
            unit=design,
            first_name="Adaeze",
            last_name="Okonkwo",
        )
        self.client.force_authenticate(in_unit)
        unit_response = self.client.get(self.url)
        self.assertEqual(unit_response.status_code, status.HTTP_200_OK)
        unit_office = unit_response.data["out_of_office"]
        self.assertEqual(unit_office["scope"], "unit")
        self.assertEqual(unit_office["scope_label"], "Design")
        self.assertEqual(unit_office["count"], 1)
        self.assertEqual(unit_office["people"][0]["name"], "Ngozi Eze")
        self.assertEqual(unit_office["people"][0]["leave_type"], "Annual")
        self.assertEqual(str(unit_office["people"][0]["until"]), later.end_date.isoformat())
        self.assertEqual(unit_office["people"][0]["place"], "")
        self.assertEqual(unit_response.data["leave"]["out_today_count"], 1)

        no_unit = make_user(
            "nounit.dash@test.com",
            roles=[RoleName.EMPLOYEE],
            department=self.dept_a,
            first_name="Ife",
            last_name="Adeyemi",
        )
        self.client.force_authenticate(no_unit)
        department_response = self.client.get(self.url)
        department_names = [
            person["name"]
            for person in department_response.data["out_of_office"]["people"]
        ]
        self.assertEqual(department_response.data["out_of_office"]["scope"], "department")
        self.assertEqual(department_names, ["Ngozi Eze", "Tunde Bello"])
        self.assertEqual(department_response.data["out_of_office"]["people"][0]["place"], "Design")

        manager = make_user(
            "manager.dash@test.com",
            roles=[RoleName.LINE_MANAGER, RoleName.EMPLOYEE],
            unit=design,
            first_name="Chinedu",
            last_name="Obi",
        )
        self.client.force_authenticate(manager)
        manager_response = self.client.get(self.url)
        manager_names = [
            person["name"]
            for person in manager_response.data["out_of_office"]["people"]
        ]
        self.assertEqual(manager_response.data["out_of_office"]["scope"], "department")
        self.assertEqual(manager_names, ["Ngozi Eze", "Tunde Bello"])

        self.client.force_authenticate(self.hr)
        company_names = [
            person["name"] for person in self.client.get(self.url).data["out_of_office"]["people"]
        ]
        self.assertEqual(company_names, ["Ngozi Eze", "Tunde Bello"])

        self.client.force_authenticate(self.md)
        md_office = self.client.get(self.url).data["out_of_office"]
        self.assertEqual(md_office["scope"], "company")
        self.assertEqual([person["name"] for person in md_office["people"]], company_names)
        self.assertEqual(md_office["people"][0]["place"], "Engineering")

        ed = make_user(
            "ed.dash@test.com",
            roles=[RoleName.EXECUTIVE_DIRECTOR],
            first_name="Zainab",
            last_name="Lawal",
        )
        self.client.force_authenticate(ed)
        self.assertEqual(
            self.client.get(self.url).data["out_of_office"]["scope"],
            "company",
        )

        colleague.is_active = False
        colleague.save(update_fields=["is_active", "updated_at"])
        self.client.force_authenticate(in_unit)
        after_inactive = self.client.get(self.url).data["out_of_office"]
        self.assertEqual(after_inactive["count"], 0)
        self.assertEqual(after_inactive["people"], [])

        unassigned = make_user(
            "unassigned.dash@test.com",
            roles=[RoleName.EMPLOYEE],
            first_name="No",
            last_name="Org",
        )
        self.client.force_authenticate(unassigned)
        unassigned_office = self.client.get(self.url).data
        self.assertEqual(unassigned_office["out_of_office"]["scope"], "none")
        self.assertEqual(unassigned_office["out_of_office"]["people"], [])
        self.assertIsNone(unassigned_office["leave"]["out_today_count"])

    def test_placement_uses_the_profile_department_unit_and_team(self):
        manager = make_user(
            "placement.manager@test.com",
            roles=[RoleName.LINE_MANAGER],
            department=self.dept_a,
            first_name="Ada",
            last_name="Okoye",
        )
        self.dept_a.line_manager = manager
        self.dept_a.save(update_fields=["line_manager", "updated_at"])

        design = make_unit(self.dept_a, "Design")
        brand = Team.objects.create(name="Brand", unit=design)
        team_lead = make_user(
            "placement.lead@test.com",
            roles=[RoleName.TEAM_LEAD],
            unit=design,
            first_name="Kunle",
            last_name="Ade",
        )
        team_lead.team = brand
        team_lead.save(update_fields=["team", "updated_at"])
        brand.team_lead = team_lead
        brand.save(update_fields=["team_lead", "updated_at"])

        member = make_user(
            "placement.member@test.com",
            roles=[RoleName.EMPLOYEE],
            unit=design,
            first_name="Ngozi",
            last_name="Eze",
        )
        member.team = brand
        member.save(update_fields=["team", "updated_at"])
        management = make_department("Management")
        DepartmentMembership.objects.create(user=member, department=management)

        self.client.force_authenticate(member)
        placement = self.client.get(self.url).data["placement"]
        self.assertEqual(
            placement["department"],
            {"name": "Engineering", "lead_id": str(manager.id), "lead_name": "Ada Okoye"},
        )
        self.assertEqual(
            placement["unit"],
            {"name": "Design", "lead_id": None, "lead_name": None},
        )
        self.assertEqual(
            placement["team"],
            {"name": "Brand", "lead_id": str(team_lead.id), "lead_name": "Kunle Ade"},
        )

        no_team = make_user(
            "placement.noteam@test.com",
            roles=[RoleName.EMPLOYEE],
            unit=design,
        )
        self.client.force_authenticate(no_team)
        missing_team = self.client.get(self.url).data["placement"]
        self.assertEqual(missing_team["unit"]["name"], "Design")
        self.assertIsNone(missing_team["unit"]["lead_name"])
        self.assertIsNone(missing_team["team"]["name"])
        self.assertIsNone(missing_team["team"]["lead_id"])

        self.client.force_authenticate(manager)
        manager_placement = self.client.get(self.url).data["placement"]
        self.assertEqual(manager_placement["department"]["lead_id"], str(manager.id))
        self.assertEqual(manager_placement["department"]["lead_name"], "Ada Okoye")
        self.assertIsNone(manager_placement["unit"]["name"])

        self.client.force_authenticate(self.md)
        empty = self.client.get(self.url).data["placement"]
        self.assertEqual(
            empty,
            {
                "department": {"name": None, "lead_id": None, "lead_name": None},
                "unit": {"name": None, "lead_id": None, "lead_name": None},
                "team": {"name": None, "lead_id": None, "lead_name": None},
            },
        )
