from django.urls import path
from rest_framework.routers import DefaultRouter

from .throttled_auth_views import ThrottledTokenObtainPairView, ThrottledTokenRefreshView
from .document_views import (
    CertificationDetailView,
    CertificationFileLinkView,
    CertificationFileView,
    CertificationListCreateView,
    PersonnelDocumentDetailView,
    PersonnelDocumentLinkView,
    PersonnelDocumentListCreateView,
    PersonnelPassportView,
    QualificationDetailView,
    QualificationFileLinkView,
    QualificationFileView,
    QualificationListCreateView,
)
from .views import (
    AssignRoleView,
    DepartmentBulkAddMembersView,
    DepartmentBulkRemoveMembersView,
    DepartmentDetailView,
    DepartmentLineManagerView,
    DepartmentMembersView,
    DepartmentViewSet,
    EmployeeConfirmView,
    MagicLinkExchangeView,
    MagicLinkInspectView,
    MeView,
    PasswordChangeView,
    PasswordResetView,
    RegisterView,
    RemoveRoleView,
    RoleViewSet,
    TeamViewSet,
    TutorialProgressView,
    UnitViewSet,
    UserDepartmentUpdateView,
    UserPersonnelDetailView,
    UserViewSet,
    UserProfileView,
)

auth_urlpatterns = [
    path("login/", ThrottledTokenObtainPairView.as_view(), name="token-obtain-pair"),
    path("token/refresh/", ThrottledTokenRefreshView.as_view(), name="token-refresh"),
    path("register/", RegisterView.as_view(), name="register"),
    path("me/", MeView.as_view(), name="me"),
    path(
        "me/tutorial-progress/",
        TutorialProgressView.as_view(),
        name="tutorial-progress",
    ),
    path("profile/", UserProfileView.as_view(), name="profile"),
    path("password/change/", PasswordChangeView.as_view(), name="password-change"),
    path("magic-link/exchange/", MagicLinkExchangeView.as_view(), name="magic-link-exchange"),
    path("magic-link/inspect/", MagicLinkInspectView.as_view(), name="magic-link-inspect"),
]

role_router = DefaultRouter()
role_router.register(r"users", UserViewSet, basename="user")
role_router.register(r"roles", RoleViewSet, basename="role")
role_router.register(r"units", UnitViewSet, basename="unit")
role_router.register(r"teams", TeamViewSet, basename="team")

role_urlpatterns = role_router.urls + [
    path(
        "employees/<uuid:pk>/confirm/",
        EmployeeConfirmView.as_view(),
        name="employee-confirm",
    ),
    path(
        "users/<uuid:user_id>/personnel/",
        UserPersonnelDetailView.as_view(),
        name="user-personnel-detail",
    ),
    path(
        "users/<uuid:user_id>/qualifications/",
        QualificationListCreateView.as_view(),
        name="user-qualifications",
    ),
    path(
        "users/<uuid:user_id>/qualifications/<uuid:qualification_id>/",
        QualificationDetailView.as_view(),
        name="user-qualification-detail",
    ),
    path(
        "users/<uuid:user_id>/qualifications/<uuid:qualification_id>/file/",
        QualificationFileView.as_view(),
        name="user-qualification-file",
    ),
    path(
        "users/<uuid:user_id>/qualifications/<uuid:qualification_id>/file/link/",
        QualificationFileLinkView.as_view(),
        name="user-qualification-file-link",
    ),
    path(
        "users/<uuid:user_id>/certifications/",
        CertificationListCreateView.as_view(),
        name="user-certifications",
    ),
    path(
        "users/<uuid:user_id>/certifications/<uuid:certification_id>/",
        CertificationDetailView.as_view(),
        name="user-certification-detail",
    ),
    path(
        "users/<uuid:user_id>/certifications/<uuid:certification_id>/file/",
        CertificationFileView.as_view(),
        name="user-certification-file",
    ),
    path(
        "users/<uuid:user_id>/certifications/<uuid:certification_id>/file/link/",
        CertificationFileLinkView.as_view(),
        name="user-certification-file-link",
    ),
    path(
        "users/<uuid:user_id>/passport/",
        PersonnelPassportView.as_view(),
        name="user-passport",
    ),
    path(
        "users/<uuid:user_id>/documents/",
        PersonnelDocumentListCreateView.as_view(),
        name="user-personnel-documents",
    ),
    path(
        "users/<uuid:user_id>/documents/<uuid:document_id>/",
        PersonnelDocumentDetailView.as_view(),
        name="user-personnel-document-detail",
    ),
    path(
        "users/<uuid:user_id>/documents/<uuid:document_id>/link/",
        PersonnelDocumentLinkView.as_view(),
        name="user-personnel-document-link",
    ),
    path("users/<uuid:user_id>/roles/", AssignRoleView.as_view(), name="user-role-assign"),
    path(
        "users/<uuid:user_id>/roles/<uuid:role_id>/",
        RemoveRoleView.as_view(),
        name="user-role-remove",
    ),
    path(
        "users/<uuid:user_id>/password/reset/",
        PasswordResetView.as_view(),
        name="user-password-reset",
    ),
]

department_router = DefaultRouter()
department_router.register(r"departments", DepartmentViewSet, basename="department")

department_urlpatterns = department_router.urls + [
    path(
        "users/<uuid:user_id>/department/",
        UserDepartmentUpdateView.as_view(),
        name="user-department-update",
    ),
    path(
        "departments/<uuid:pk>/line-manager/",
        DepartmentLineManagerView.as_view(),
        name="department-line-manager",
    ),
    path(
        "departments/<uuid:pk>/members/",
        DepartmentMembersView.as_view(),
        name="department-members",
    ),
    path(
        "departments/<uuid:pk>/detail/",
        DepartmentDetailView.as_view(),
        name="department-detail",
    ),
    path(
        "departments/<uuid:pk>/bulk-add-members/",
        DepartmentBulkAddMembersView.as_view(),
        name="department-bulk-add-members",
    ),
    path(
        "departments/<uuid:pk>/bulk-remove-members/",
        DepartmentBulkRemoveMembersView.as_view(),
        name="department-bulk-remove-members",
    ),
]
