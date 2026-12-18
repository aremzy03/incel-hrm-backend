from django.contrib import admin
from django.contrib.auth.admin import UserAdmin as BaseUserAdmin

from .models import (
    Certification,
    Department,
    MagicLinkToken,
    PersonnelDocument,
    Qualification,
    Role,
    Team,
    Unit,
    User,
    UserRole,
)


@admin.register(User)
class UserAdmin(BaseUserAdmin):
    list_display = (
        "email",
        "first_name",
        "last_name",
        "department",
        "unit",
        "team",
        "confirmation_status",
        "confirmation_date",
        "is_staff",
        "is_active",
        "date_joined",
    )
    list_filter = (
        "is_staff",
        "is_active",
        "is_superuser",
        "confirmation_status",
        "department",
        "unit",
        "team",
    )
    search_fields = ("email", "first_name", "last_name")
    ordering = ("-date_joined",)

    fieldsets = (
        (None, {"fields": ("email", "password")}),
        ("Personal info", {"fields": ("first_name", "last_name", "phone", "department", "unit", "team")}),
        (
            "Employment / confirmation",
            {"fields": ("confirmation_status", "confirmation_date")},
        ),
        (
            "Permissions",
            {
                "fields": (
                    "is_active",
                    "is_staff",
                    "is_superuser",
                    "groups",
                    "user_permissions",
                )
            },
        ),
        ("Important dates", {"fields": ("last_login", "date_joined")}),
    )

    add_fieldsets = (
        (
            None,
            {
                "classes": ("wide",),
                "fields": ("email", "password1", "password2", "first_name", "last_name"),
            },
        ),
    )

    readonly_fields = ("date_joined", "updated_at")


@admin.register(Role)
class RoleAdmin(admin.ModelAdmin):
    list_display = ("name", "description", "created_at")
    search_fields = ("name",)
    readonly_fields = ("id", "created_at")


@admin.register(UserRole)
class UserRoleAdmin(admin.ModelAdmin):
    list_display = ("user", "role")
    list_filter = ("role",)
    search_fields = ("user__email", "role__name")
    readonly_fields = ("id",)


@admin.register(Department)
class DepartmentAdmin(admin.ModelAdmin):
    list_display = ("name", "description", "created_at")
    search_fields = ("name",)
    readonly_fields = ("id", "created_at", "updated_at")


@admin.register(Unit)
class UnitAdmin(admin.ModelAdmin):
    list_display = ("name", "department", "supervisor", "created_at")
    search_fields = ("name", "department__name")
    readonly_fields = ("id", "created_at", "updated_at")


@admin.register(Team)
class TeamAdmin(admin.ModelAdmin):
    list_display = ("name", "unit", "team_lead", "created_at")
    search_fields = ("name", "unit__name", "unit__department__name", "team_lead__email")
    readonly_fields = ("id", "created_at", "updated_at")


@admin.register(PersonnelDocument)
class PersonnelDocumentAdmin(admin.ModelAdmin):
    list_display = (
        "original_filename",
        "category",
        "employee",
        "size",
        "uploaded_by",
        "created_at",
    )
    list_filter = ("category", "content_type")
    search_fields = ("original_filename", "employee__email", "uploaded_by__email")
    readonly_fields = ("id", "created_at", "updated_at", "size", "content_type")


@admin.register(Qualification)
class QualificationAdmin(admin.ModelAdmin):
    list_display = ("school", "course", "degree", "employee", "created_at")
    search_fields = ("school", "course", "degree", "employee__email")
    readonly_fields = ("id", "created_at", "updated_at")


@admin.register(Certification)
class CertificationAdmin(admin.ModelAdmin):
    list_display = ("institution", "course", "license_number", "employee", "created_at")
    search_fields = ("institution", "course", "license_number", "employee__email")
    readonly_fields = ("id", "created_at", "updated_at")


@admin.register(MagicLinkToken)
class MagicLinkTokenAdmin(admin.ModelAdmin):
    list_display = (
        "user",
        "destination_path",
        "created_at",
        "expires_at",
        "consumed_at",
        "consumed_by_ip",
    )
    list_filter = ("consumed_at", "created_at", "expires_at")
    search_fields = ("user__email", "destination_path", "consumed_by_ip")
    readonly_fields = (
        "id",
        "token_hash",
        "created_at",
        "expires_at",
        "consumed_at",
        "consumed_by_ip",
        "consumed_user_agent",
    )

