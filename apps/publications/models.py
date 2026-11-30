import os
import uuid

from django.conf import settings
from django.db import models

from .storage import PublicationStorage


def publication_original_upload_to(instance, filename):
    """Store the original under a UUID name. The readable name stays on the row."""
    ext = os.path.splitext((filename or "").replace("\\", "/"))[1].lower()
    if ext != ".pdf":
        ext = ""
    return f"{uuid.uuid4().hex}{ext}"


class PublicationCategory(models.TextChoices):
    POLICY = "policy", "Policy"
    HANDBOOK = "handbook", "Handbook"
    CIRCULAR = "circular", "Circular"
    NOTICE = "notice", "Notice"


class PublicationStatus(models.TextChoices):
    DRAFT = "draft", "Draft"
    PUBLISHED = "published", "Published"
    ARCHIVED = "archived", "Archived"


class Publication(models.Model):
    """A company document HR writes and staff read. Not a leave policy."""

    id = models.UUIDField(primary_key=True, default=uuid.uuid4, editable=False)
    title = models.CharField(max_length=200)
    slug = models.SlugField(max_length=80, unique=True)
    summary = models.CharField(max_length=400, blank=True)
    body = models.TextField(blank=True)
    original_file = models.FileField(
        storage=PublicationStorage(),
        upload_to=publication_original_upload_to,
        null=True,
        blank=True,
    )
    original_filename = models.CharField(max_length=255, null=True, blank=True)
    original_content_type = models.CharField(max_length=128, null=True, blank=True)
    original_size = models.PositiveIntegerField(null=True, blank=True)
    category = models.CharField(
        max_length=16,
        choices=PublicationCategory.choices,
        default=PublicationCategory.POLICY,
    )
    status = models.CharField(
        max_length=16,
        choices=PublicationStatus.choices,
        default=PublicationStatus.DRAFT,
    )
    effective_on = models.DateField(null=True, blank=True)
    published_at = models.DateTimeField(null=True, blank=True)
    published_by = models.ForeignKey(
        settings.AUTH_USER_MODEL,
        on_delete=models.SET_NULL,
        null=True,
        blank=True,
        related_name="publications_published",
    )
    created_by = models.ForeignKey(
        settings.AUTH_USER_MODEL,
        on_delete=models.SET_NULL,
        null=True,
        blank=True,
        related_name="publications_created",
    )
    updated_by = models.ForeignKey(
        settings.AUTH_USER_MODEL,
        on_delete=models.SET_NULL,
        null=True,
        blank=True,
        related_name="publications_updated",
    )
    created_at = models.DateTimeField(auto_now_add=True)
    updated_at = models.DateTimeField(auto_now=True)

    class Meta:
        ordering = ["-published_at", "-updated_at"]
        indexes = [
            models.Index(fields=["status", "-published_at"]),
        ]

    def __str__(self):
        return self.title
