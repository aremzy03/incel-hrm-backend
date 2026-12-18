"""Upload rules for staff profile documents, qualifications, and certifications.

Leave attachments stay in apps.leave. This module validates personnel files
and enforces the per-person caps.
"""

import os

from django.contrib.auth import get_user_model
from django.db import transaction
from rest_framework.exceptions import ValidationError

from .models import Certification, PersonnelDocument, PersonnelDocumentCategory, Qualification
from .personnel_completeness import refresh_stored_completeness

User = get_user_model()

MAX_QUALIFICATION_ROWS = 10
MAX_CERTIFICATION_ROWS = 10
MAX_FILE_BYTES = 5 * 1024 * 1024
ALLOWED_CONTENT_TYPES = {
    "application/pdf": ".pdf",
    "image/jpeg": ".jpg",
    "image/png": ".png",
    "image/webp": ".webp",
}
IMAGE_CONTENT_TYPES = {
    "image/jpeg": ".jpg",
    "image/png": ".png",
    "image/webp": ".webp",
}
# Passport and proof of address replace the previous file. NYSC adds up to 10.
# Next of kin adds until there are two.
CATEGORY_RULES = {
    PersonnelDocumentCategory.PASSPORT: {"cap": 1, "replace": True, "images_only": True},
    PersonnelDocumentCategory.NYSC: {"cap": 10, "replace": False, "images_only": False},
    PersonnelDocumentCategory.PROOF_OF_ADDRESS: {"cap": 1, "replace": True, "images_only": False},
    PersonnelDocumentCategory.NEXT_OF_KIN: {"cap": 2, "replace": False, "images_only": False},
}

FILE_REQUIRED = "Choose a file to upload."
FILE_EMPTY = "The file is empty."
FILE_TOO_LARGE = "File must be 5 MB or smaller."
FILE_TYPE_REJECTED = "Upload a PDF, JPEG, PNG, or WebP file."
PHOTO_TYPE_REJECTED = "Upload a JPEG, PNG, or WebP photo."
QUALIFICATION_CAP = "A person can have at most 10 qualifications."
CERTIFICATION_CAP = "A person can have at most 10 certifications."
CATEGORY_CAP_MESSAGES = {
    PersonnelDocumentCategory.NYSC: "NYSC certificates can have at most 10 files.",
    PersonnelDocumentCategory.NEXT_OF_KIN: "Next of kin can have at most 2 documents.",
}


def category_cap_message(category: str) -> str:
    return CATEGORY_CAP_MESSAGES.get(
        category,
        "This document list is full.",
    )


def _normalize_content_type(value) -> str:
    content_type = (value or "").split(";")[0].strip().lower()
    if content_type == "image/jpg":
        return "image/jpeg"
    return content_type


def _peek(uploaded, size: int) -> bytes:
    uploaded.seek(0)
    header = uploaded.read(size) or b""
    uploaded.seek(0)
    return header


def _matches_content_type(content_type: str, header: bytes) -> bool:
    if content_type == "application/pdf":
        return header.startswith(b"%PDF")
    if content_type == "image/jpeg":
        return header.startswith(b"\xff\xd8\xff")
    if content_type == "image/png":
        return header.startswith(b"\x89PNG\r\n\x1a\n")
    if content_type == "image/webp":
        return len(header) >= 12 and header[:4] == b"RIFF" and header[8:12] == b"WEBP"
    return False


def safe_original_filename(name: str) -> str:
    cleaned = os.path.basename((name or "").replace("\\", "/"))
    cleaned = cleaned.replace("\r", "").replace("\n", "").strip()
    return (cleaned or "document")[:255]


def validate_personnel_file(uploaded):
    """Return (content_type, size) or raise ValidationError."""
    if uploaded is None:
        raise ValidationError({"file": FILE_REQUIRED})
    size = getattr(uploaded, "size", None)
    if not size:
        raise ValidationError({"file": FILE_EMPTY})
    if size > MAX_FILE_BYTES:
        raise ValidationError({"file": FILE_TOO_LARGE})
    content_type = _normalize_content_type(getattr(uploaded, "content_type", ""))
    if content_type not in ALLOWED_CONTENT_TYPES:
        raise ValidationError({"file": FILE_TYPE_REJECTED})
    if not _matches_content_type(content_type, _peek(uploaded, 16)):
        raise ValidationError({"file": FILE_TYPE_REJECTED})
    return content_type, size


def delete_stored_personnel_file(file_field):
    """Remove the stored object when a row goes away. Missing files are ignored."""
    name = getattr(file_field, "name", "") or ""
    if not name:
        return
    file_field.storage.delete(name)


def parse_document_category(value):
    category = (value or "").strip().upper()
    if category not in CATEGORY_RULES:
        raise ValidationError(
            {
                "category": (
                    "Category must be PASSPORT, NYSC, PROOF_OF_ADDRESS, or NEXT_OF_KIN."
                )
            }
        )
    return category


def _prepare_upload(uploaded):
    content_type, size = validate_personnel_file(uploaded)
    original = safe_original_filename(getattr(uploaded, "name", ""))
    uploaded.name = f"upload{ALLOWED_CONTENT_TYPES[content_type]}"
    return content_type, size, original


def save_personnel_document(employee, uploaded, category, user) -> PersonnelDocument:
    """Validate and store one profile document.

    Passport and proof of address replace the previous file and delete the
    stored object. NYSC adds a file up to 10. Next of kin adds a file until
    there are two. A passport must be an image.
    """
    content_type, size, original = _prepare_upload(uploaded)
    rule = CATEGORY_RULES[category]
    if rule["images_only"] and content_type not in IMAGE_CONTENT_TYPES:
        raise ValidationError({"file": PHOTO_TYPE_REJECTED})
    with transaction.atomic():
        User.objects.select_for_update().get(pk=employee.pk)
        existing = list(
            PersonnelDocument.objects.select_for_update()
            .filter(employee=employee, category=category)
            .order_by("created_at", "id")
        )
        if rule["replace"] and existing:
            document = existing[-1]
            previous_name = document.file.name if document.file else ""
            storage = document.file.storage
            extras = existing[:-1]
            document.original_filename = original
            document.content_type = content_type
            document.size = size
            document.uploaded_by = user
            document.file = uploaded
            document.save()
            saved_name = document.file.name
            for extra in extras:
                extra.delete()
        else:
            if len(existing) >= rule["cap"]:
                raise ValidationError({"file": category_cap_message(category)})
            document = PersonnelDocument(
                employee=employee,
                category=category,
                original_filename=original,
                content_type=content_type,
                size=size,
                uploaded_by=user,
            )
            document.file = uploaded
            document.save()
            previous_name = ""
            saved_name = document.file.name
            storage = document.file.storage
    if previous_name and previous_name != saved_name:
        storage.delete(previous_name)
    return document


def create_qualification(employee, fields) -> Qualification:
    with transaction.atomic():
        User.objects.select_for_update().get(pk=employee.pk)
        if Qualification.objects.filter(employee=employee).count() >= MAX_QUALIFICATION_ROWS:
            raise ValidationError(QUALIFICATION_CAP)
        row = Qualification.objects.create(employee=employee, **fields)
    refresh_stored_completeness(employee)
    return row


def create_certification(employee, fields) -> Certification:
    with transaction.atomic():
        User.objects.select_for_update().get(pk=employee.pk)
        if Certification.objects.filter(employee=employee).count() >= MAX_CERTIFICATION_ROWS:
            raise ValidationError(CERTIFICATION_CAP)
        return Certification.objects.create(employee=employee, **fields)


def save_row_fields(row, fields, *, refresh_completeness=False):
    for name, value in fields.items():
        setattr(row, name, value)
    row.save()
    if refresh_completeness:
        refresh_stored_completeness(row.employee)
    return row


def attach_row_file(row, uploaded, user):
    """Create or replace the single file on a qualification or certification.

    Returns True when the row had no file before this upload.
    The previous stored object is deleted after the new one is saved.
    """
    content_type, size, original = _prepare_upload(uploaded)
    with transaction.atomic():
        locked = row.__class__.objects.select_for_update().get(pk=row.pk)
        previous_name = locked.file.name if locked.file else ""
        storage = locked.file.storage
        locked.original_filename = original
        locked.content_type = content_type
        locked.size = size
        locked.uploaded_by = user
        locked.file = uploaded
        locked.save()
        saved_name = locked.file.name
    if previous_name and previous_name != saved_name:
        storage.delete(previous_name)
    row.refresh_from_db()
    return not previous_name


def clear_row_file(row):
    """Delete the stored object and keep the row. No-op fields stay empty."""
    with transaction.atomic():
        locked = row.__class__.objects.select_for_update().get(pk=row.pk)
        if not locked.file:
            return False
        locked.file.delete(save=False)
        locked.original_filename = ""
        locked.content_type = ""
        locked.size = None
        locked.uploaded_by = None
        locked.save(
            update_fields=[
                "file",
                "original_filename",
                "content_type",
                "size",
                "uploaded_by",
                "updated_at",
            ]
        )
    row.refresh_from_db()
    return True


def delete_row(row, *, refresh_completeness=False):
    employee = row.employee
    row.delete()
    if refresh_completeness:
        refresh_stored_completeness(employee)
