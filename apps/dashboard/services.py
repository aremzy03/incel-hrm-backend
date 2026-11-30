"""Role-scoped staff dashboard.

Counts and action rows use the same list querysets as leave, loans, and
appraisals, then keep only the stage this person can act on. Counts are not
paginated.
"""

from decimal import Decimal

from django.db.models import F, Q, Sum
from django.db.models.functions import Coalesce
from django.utils import timezone

from apps.accounts.models import RoleName
from apps.appraisal.models import AppraisalCycleStatus, EmployeeAppraisalStatus
from apps.appraisal.views import EmployeeAppraisalViewSet
from apps.leave.models import LeaveRequest, LeaveRequestStatus
from apps.leave.views import LeaveRequestViewSet
from apps.loan.models import LoanApplicationStatus
from apps.loan.views import LoanApplicationViewSet

ACTION_LIMIT = 10
OOO_LIMIT = 50

COMPANY_OUT_OF_OFFICE_ROLES = (
    RoleName.HR,
    RoleName.EXECUTIVE_DIRECTOR,
    RoleName.MANAGING_DIRECTOR,
)

LEAVE_ACTION_STATUS = {
    RoleName.TEAM_LEAD: LeaveRequestStatus.PENDING_TEAM_LEAD,
    RoleName.SUPERVISOR: LeaveRequestStatus.PENDING_SUPERVISOR,
    RoleName.LINE_MANAGER: LeaveRequestStatus.PENDING_MANAGER,
    RoleName.HR: LeaveRequestStatus.PENDING_HR,
    RoleName.EXECUTIVE_DIRECTOR: LeaveRequestStatus.PENDING_ED,
}

LEAVE_PENDING_STATUSES = (
    LeaveRequestStatus.PENDING_TEAM_LEAD,
    LeaveRequestStatus.PENDING_SUPERVISOR,
    LeaveRequestStatus.PENDING_MANAGER,
    LeaveRequestStatus.PENDING_HR,
    LeaveRequestStatus.PENDING_ED,
)

LOAN_ACTION_STATUS = {
    RoleName.LINE_MANAGER: LoanApplicationStatus.PENDING_MANAGER,
    RoleName.HR: LoanApplicationStatus.PENDING_HR,
    RoleName.EXECUTIVE_DIRECTOR: LoanApplicationStatus.PENDING_ED,
    RoleName.MANAGING_DIRECTOR: LoanApplicationStatus.PENDING_MD,
}

LOAN_PENDING_STATUSES = (
    LoanApplicationStatus.PENDING_MANAGER,
    LoanApplicationStatus.PENDING_HR,
    LoanApplicationStatus.PENDING_ED,
    LoanApplicationStatus.PENDING_MD,
)

OWN_APPRAISAL_ACTION_STATUSES = (
    EmployeeAppraisalStatus.NOT_STARTED,
    EmployeeAppraisalStatus.DRAFT,
    EmployeeAppraisalStatus.REOPENED_FOR_EMPLOYEE,
    EmployeeAppraisalStatus.PENDING_APPRAISEE_ACCEPTANCE,
)

TEAM_APPRAISAL_ACTION_STATUSES = (
    EmployeeAppraisalStatus.SELF_SUBMITTED,
    EmployeeAppraisalStatus.REOPENED_FOR_SUPERVISOR,
)


def build_dashboard(request) -> dict:
    user = request.user
    leave_qs = _scoped(LeaveRequestViewSet, request)
    loan_qs = _scoped(LoanApplicationViewSet, request)
    appraisal_qs = _scoped(EmployeeAppraisalViewSet, request)

    leave_statuses = _statuses_for(user, LEAVE_ACTION_STATUS)
    loan_statuses = _statuses_for(user, LOAN_ACTION_STATUS)

    actions = _actions(
        user=user,
        leave_qs=leave_qs,
        leave_statuses=leave_statuses,
        loan_qs=loan_qs,
        loan_statuses=loan_statuses,
        appraisal_qs=appraisal_qs,
    )

    office = _out_of_office(user)
    leave = _leave_summary(user, leave_qs, leave_statuses)
    leave["out_today_count"] = office["count"] if office["scope"] != "none" else None
    loans = _loan_summary(user, loan_qs, loan_statuses)
    appraisals = _appraisal_summary(user, appraisal_qs)

    return {
        "actions": actions,
        "leave": leave,
        "loans": loans,
        "appraisals": appraisals,
        "out_of_office": office,
        "placement": _placement(user),
        "quick_actions": _quick_actions(
            leave_queue=leave["queue_count"],
            loan_queue=loans["queue_count"],
            appraisals=appraisals,
            appraisal_qs=appraisal_qs,
            user=user,
        ),
    }


def _scoped(view_cls, request):
    view = view_cls()
    view.request = request
    view.args = ()
    view.kwargs = {}
    view.format_kwarg = None
    view.action = "list"
    return view.get_queryset()


def _statuses_for(user, mapping: dict) -> list:
    return [status for role, status in mapping.items() if user.has_role(role)]


def _display_name(person) -> str:
    name = f"{person.first_name or ''} {person.last_name or ''}".strip()
    return name or person.email


def _placement_group(group, lead_attr: str) -> dict:
    if group is None:
        return {"name": None, "lead_id": None, "lead_name": None}
    lead = getattr(group, lead_attr)
    return {
        "name": group.name,
        "lead_id": str(lead.pk) if lead is not None else None,
        "lead_name": _display_name(lead) if lead is not None else None,
    }


def _placement(user) -> dict:
    person = (
        user.__class__.objects.select_related(
            "department__line_manager",
            "unit__supervisor",
            "team__team_lead",
        ).get(pk=user.pk)
    )
    return {
        "department": _placement_group(person.department, "line_manager"),
        "unit": _placement_group(person.unit, "supervisor"),
        "team": _placement_group(person.team, "team_lead"),
    }


def _money(amount) -> str:
    quantized = Decimal(amount).quantize(Decimal("0.01"))
    return f"NGN {quantized:,.2f}"


def _actions(*, user, leave_qs, leave_statuses, loan_qs, loan_statuses, appraisal_qs):
    ranked = []

    if leave_statuses:
        leave_rows = (
            leave_qs.filter(status__in=leave_statuses)
            .annotate(
                dashboard_waiting_since=Coalesce("stage_entered_at", "updated_at")
            )
            .order_by("-dashboard_waiting_since", "-id")[:ACTION_LIMIT]
        )
        for row in leave_rows:
            waiting = row.dashboard_waiting_since
            ranked.append(
                (
                    waiting,
                    str(row.pk),
                    {
                        "module": "leave",
                        "id": str(row.pk),
                        "title": _display_name(row.employee),
                        "subtitle": (
                            f"{row.leave_type.name} · {row.get_status_display()}"
                        ),
                        "href": f"/leave/requests/{row.pk}",
                        "waiting_since": waiting,
                    },
                )
            )

    if loan_statuses:
        loan_rows = loan_qs.filter(status__in=loan_statuses).order_by(
            "-updated_at", "-id"
        )[:ACTION_LIMIT]
        for row in loan_rows:
            ranked.append(
                (
                    row.updated_at,
                    str(row.pk),
                    {
                        "module": "loan",
                        "id": str(row.pk),
                        "title": _display_name(row.employee),
                        "subtitle": f"{row.loan_type.name} · {_money(row.amount)}",
                        "href": f"/loans/requests/{row.pk}",
                        "waiting_since": row.updated_at,
                    },
                )
            )

    appraisal_filter = _appraisal_action_filter(user)
    if appraisal_filter is not None:
        appraisal_rows = (
            appraisal_qs.filter(appraisal_filter)
            .distinct()
            .order_by("-updated_at", "-id")[:ACTION_LIMIT]
        )
        for row in appraisal_rows:
            title = (
                "Your appraisal"
                if row.employee_id == user.pk
                else _display_name(row.employee)
            )
            cycle_name = row.cycle.name if row.cycle_id else "Appraisal"
            ranked.append(
                (
                    row.updated_at,
                    str(row.pk),
                    {
                        "module": "appraisal",
                        "id": str(row.pk),
                        "title": title,
                        "subtitle": f"{cycle_name} · {row.get_status_display()}",
                        "href": f"/appraisals/{row.pk}",
                        "waiting_since": row.updated_at,
                    },
                )
            )

    ranked.sort(key=lambda item: (item[0], item[1]), reverse=True)
    return [item[2] for item in ranked[:ACTION_LIMIT]]


def _appraisal_action_filter(user):
    parts = [
        Q(
            employee=user,
            cycle__status=AppraisalCycleStatus.ACTIVE,
            status__in=OWN_APPRAISAL_ACTION_STATUSES,
        )
    ]
    if user.has_role(RoleName.SUPERVISOR) or user.has_role(RoleName.LINE_MANAGER):
        parts.append(
            Q(supervisor=user, status__in=TEAM_APPRAISAL_ACTION_STATUSES)
        )
    if user.has_role(RoleName.HR):
        parts.append(Q(status=EmployeeAppraisalStatus.PENDING_HR_CALIBRATION))
    if user.has_role(RoleName.EXECUTIVE_DIRECTOR) or user.has_role(
        RoleName.MANAGING_DIRECTOR
    ):
        parts.append(Q(status=EmployeeAppraisalStatus.PENDING_MANAGEMENT_DECISION))

    combined = parts[0]
    for part in parts[1:]:
        combined |= part
    return combined


def _leave_summary(user, leave_qs, leave_statuses) -> dict:
    year = timezone.localdate().year
    totals = user.leave_balances.filter(year=year).aggregate(
        available=Sum(F("allocated_days") - F("used_days") - F("pending_days"))
    )
    available = totals["available"] if totals["available"] is not None else Decimal("0")
    available = Decimal(available).quantize(Decimal("0.01"))

    pending_count = leave_qs.filter(
        employee=user, status__in=LEAVE_PENDING_STATUSES
    ).count()
    queue_count = (
        leave_qs.filter(status__in=leave_statuses).count() if leave_statuses else None
    )

    return {
        "available_days": f"{available:.2f}",
        "pending_count": pending_count,
        "queue_count": queue_count,
        "out_today_count": None,
    }


def _out_of_office_scope(user):
    """Who this person is allowed to see as out of office.

    Company roles win, then a line manager sees their department, then everyone
    else sees their unit when they have one and their department otherwise.
    """
    if any(user.has_role(role) for role in COMPANY_OUT_OF_OFFICE_ROLES):
        return "company", "Company", Q()
    if user.has_role(RoleName.LINE_MANAGER):
        if not user.department_id:
            return "none", "", None
        return (
            "department",
            user.department.name,
            Q(employee__department_id=user.department_id),
        )
    if user.unit_id:
        return "unit", user.unit.name, Q(employee__unit_id=user.unit_id)
    if user.department_id:
        return (
            "department",
            user.department.name,
            Q(employee__department_id=user.department_id),
        )
    return "none", "", None


def _out_of_office_place(scope: str, employee) -> str:
    if scope == "company" and employee.department_id:
        return employee.department.name
    if scope == "department" and employee.unit_id:
        return employee.unit.name
    return ""


def _out_of_office(user) -> dict:
    scope, scope_label, employee_filter = _out_of_office_scope(user)
    empty = {
        "scope": scope,
        "scope_label": scope_label,
        "count": 0,
        "people": [],
    }
    if employee_filter is None:
        return empty

    today = timezone.localdate()
    covered = LeaveRequest.objects.filter(
        employee_filter,
        status=LeaveRequestStatus.APPROVED,
        start_date__lte=today,
        end_date__gte=today,
        employee__is_active=True,
    )
    count = covered.values("employee_id").distinct().count()
    rows = covered.select_related(
        "employee",
        "employee__department",
        "employee__unit",
        "leave_type",
    ).order_by(
        "employee__first_name",
        "employee__last_name",
        "employee__email",
        "-end_date",
        "-id",
    )

    people = []
    seen = set()
    for row in rows:
        if row.employee_id in seen:
            continue
        if len(people) >= OOO_LIMIT:
            break
        seen.add(row.employee_id)
        people.append(
            {
                "id": str(row.employee_id),
                "name": _display_name(row.employee),
                "leave_type": row.leave_type.name,
                "until": row.end_date,
                "place": _out_of_office_place(scope, row.employee),
            }
        )

    return {
        "scope": scope,
        "scope_label": scope_label,
        "count": count,
        "people": people,
    }


def _loan_summary(user, loan_qs, loan_statuses) -> dict:
    own = loan_qs.filter(employee=user)
    queue_count = (
        loan_qs.filter(status__in=loan_statuses).count() if loan_statuses else None
    )
    return {
        "draft_count": own.filter(status=LoanApplicationStatus.DRAFT).count(),
        "pending_count": own.filter(status__in=LOAN_PENDING_STATUSES).count(),
        "active_count": own.filter(status=LoanApplicationStatus.ACTIVE).count(),
        "queue_count": queue_count,
    }


def _appraisal_summary(user, appraisal_qs) -> dict:
    own = appraisal_qs.filter(
        employee=user, cycle__status=AppraisalCycleStatus.ACTIVE
    )
    latest = own.order_by("-updated_at").first()
    own_actionable_count = own.filter(status__in=OWN_APPRAISAL_ACTION_STATUSES).count()

    team_or_org_count = None
    team_or_org_label = None
    if user.has_role(RoleName.HR):
        team_or_org_count = appraisal_qs.filter(
            status=EmployeeAppraisalStatus.PENDING_HR_CALIBRATION
        ).count()
        team_or_org_label = "HR calibration"
    elif user.has_role(RoleName.EXECUTIVE_DIRECTOR) or user.has_role(
        RoleName.MANAGING_DIRECTOR
    ):
        team_or_org_count = appraisal_qs.filter(
            status=EmployeeAppraisalStatus.PENDING_MANAGEMENT_DECISION
        ).count()
        team_or_org_label = "Management decision"
    elif user.has_role(RoleName.SUPERVISOR) or user.has_role(RoleName.LINE_MANAGER):
        team_or_org_count = appraisal_qs.filter(
            supervisor=user, status__in=TEAM_APPRAISAL_ACTION_STATUSES
        ).count()
        team_or_org_label = "Team to review"

    return {
        "own_status": latest.status if latest else None,
        "own_status_label": latest.get_status_display() if latest else None,
        "own_actionable_count": own_actionable_count,
        "team_or_org_count": team_or_org_count,
        "team_or_org_label": team_or_org_label,
    }


def _quick_actions(*, leave_queue, loan_queue, appraisals, appraisal_qs, user):
    actions = [
        {"label": "Request leave", "href": "/leave/apply"},
        {"label": "Apply for a loan", "href": "/loans/apply"},
    ]
    if appraisals["own_actionable_count"] > 0:
        href = "/appraisals/me"
        if appraisals["own_actionable_count"] == 1:
            one = (
                appraisal_qs.filter(
                    employee=user,
                    cycle__status=AppraisalCycleStatus.ACTIVE,
                    status__in=OWN_APPRAISAL_ACTION_STATUSES,
                )
                .order_by("-updated_at")
                .first()
            )
            if one is not None:
                href = f"/appraisals/{one.pk}"
        actions.append({"label": "Complete appraisal", "href": href})
    if leave_queue:
        actions.append({"label": "Review leave", "href": "/leave/admin"})
    if loan_queue:
        actions.append({"label": "Review loans", "href": "/loans/admin"})
    return actions
