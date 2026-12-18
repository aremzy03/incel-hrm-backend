from rest_framework.permissions import BasePermission

from .models import RoleName


class _HasRole(BasePermission):
    """Base class — subclasses declare `role_name`."""

    role_name: str = ""

    def has_permission(self, request, view):
        return (
            request.user
            and request.user.is_authenticated
            and request.user.has_role(self.role_name)
        )


class IsEmployee(_HasRole):
    role_name = RoleName.EMPLOYEE


class IsLineManager(_HasRole):
    role_name = RoleName.LINE_MANAGER


class IsHR(_HasRole):
    role_name = RoleName.HR


class IsExecutiveDirector(_HasRole):
    role_name = RoleName.EXECUTIVE_DIRECTOR


class IsManagingDirector(_HasRole):
    role_name = RoleName.MANAGING_DIRECTOR


class IsSupervisor(_HasRole):
    role_name = RoleName.SUPERVISOR


def _personnel_request_is_write(request, view) -> bool:
    """List and link are reads. Link is a POST, so the view declares the access."""
    access = getattr(view, "personnel_access", "read")
    if access == "write":
        return True
    if access == "read":
        return False
    if access == "list_or_create":
        return request.method not in ("GET", "HEAD", "OPTIONS")
    return request.method not in ("GET", "HEAD", "OPTIONS")


class CanAccessPersonnelRecords(BasePermission):
    """
    Owner and HR can read and write qualifications, certifications, and documents.

    Executive Director and Managing Director can list and open links for anyone,
    including another person's passport, NYSC, proof of address, and next of kin
    files. They receive 403 on
    create, update, upload, and delete of someone else's records. Their own
    records are full access because the owner check runs first.

    Line managers, supervisors, team leads, and other staff receive 403 on
    another person's records. This check is not IsOwnerOrHR: Django staff and
    directors do not gain write access to the personnel form through it.
    """

    message = "You do not have access to this person's records."

    def has_permission(self, request, view):
        user = request.user
        if not user or not user.is_authenticated:
            return False
        target_id = view.kwargs.get("user_id")
        if target_id is None:
            return False
        if user.pk == target_id:
            return True
        if user.has_role(RoleName.HR):
            return True
        if user.has_role(RoleName.EXECUTIVE_DIRECTOR) or user.has_role(RoleName.MANAGING_DIRECTOR):
            if _personnel_request_is_write(request, view):
                self.message = (
                    "You can view these records but only the employee or HR can change them."
                )
                return False
            return True
        self.message = "You do not have access to this person's records."
        return False


class IsOwnerOrHR(BasePermission):
    """
    Object-level permission: the target user, HR role, or Django staff may access the object.
    Used for personnel detail (self-service + HR).

    Executive Director and Managing Director are not included. Do not widen this
    for document reads; those use CanAccessPersonnelRecords.
    """

    def has_object_permission(self, request, view, obj):
        user = request.user
        if not user or not user.is_authenticated:
            return False
        if getattr(obj, "pk", None) == user.pk:
            return True
        if user.has_role(RoleName.HR):
            return True
        if user.is_staff:
            return True
        return False
