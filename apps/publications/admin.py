from django.contrib import admin

from .models import Publication


@admin.register(Publication)
class PublicationAdmin(admin.ModelAdmin):
    list_display = ("title", "category", "status", "published_at", "updated_at")
    list_filter = ("status", "category")
    search_fields = ("title", "summary", "body")
    exclude = ("original_file",)
    readonly_fields = (
        "slug",
        "original_filename",
        "original_content_type",
        "original_size",
        "published_at",
        "published_by",
        "created_by",
        "updated_by",
        "created_at",
        "updated_at",
    )
