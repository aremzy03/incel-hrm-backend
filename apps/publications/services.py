import os

from django.core.files.base import ContentFile
from django.db import transaction
from django.utils import timezone
from django.utils.text import slugify
from rest_framework.exceptions import ValidationError

from .models import Publication, PublicationCategory, PublicationStatus

MAX_UPLOAD_BYTES = 10 * 1024 * 1024
ALLOWED_EXTENSIONS = {
    ".pdf": "application/pdf",
}


def allocate_slug(title: str, *, exclude_pk=None) -> str:
    base = (slugify(title) or "publication")[:70].strip("-") or "publication"
    slug = base
    taken = Publication.objects.all()
    if exclude_pk is not None:
        taken = taken.exclude(pk=exclude_pk)
    suffix = 2
    while taken.filter(slug=slug).exists():
        tail = f"-{suffix}"
        slug = f"{base[: 80 - len(tail)]}{tail}"
        suffix += 1
    return slug


def publish_publication(publication: Publication, actor) -> Publication:
    if publication.status == PublicationStatus.PUBLISHED:
        raise ValidationError({"status": "This publication is already available to staff."})
    if not (publication.title or "").strip():
        raise ValidationError({"title": "Add a title before publishing."})
    has_text = bool((publication.body or "").strip())
    has_pdf = bool(publication.original_file)
    if not has_text and not has_pdf:
        raise ValidationError({"body": "Write the publication before publishing it."})
    publication.status = PublicationStatus.PUBLISHED
    publication.published_at = timezone.now()
    publication.published_by = actor
    publication.updated_by = actor
    publication.save(
        update_fields=[
            "status",
            "published_at",
            "published_by",
            "updated_by",
            "updated_at",
        ]
    )
    return publication


def _file_error(message: str) -> ValidationError:
    return ValidationError({"file": message})


def _safe_filename(name: str) -> str:
    cleaned = os.path.basename((name or "").replace("\\", "/"))
    cleaned = cleaned.replace("\r", "").replace("\n", "").strip()
    if not cleaned:
        return "upload"
    if len(cleaned) <= 255:
        return cleaned
    stem, ext = os.path.splitext(cleaned)
    ext = ext[:20]
    keep = 255 - len(ext)
    return f"{stem[:keep]}{ext}" or "upload"


def _title_from_filename(filename: str) -> str:
    stem = os.path.splitext(filename)[0].strip()[:200].strip()
    return stem or "Publication"


def _read_upload(uploaded) -> bytes:
    uploaded.seek(0)
    payload = uploaded.read() or b""
    try:
        uploaded.seek(0)
    except (OSError, AttributeError):
        pass
    return payload


def read_publication_pdf(uploaded):
    """Return ``(filename, content_type, payload)`` or raise.

    A wrong type, a file over 10 MB, or a file that is not a PDF raises
    ``ValidationError`` and does not create a publication.
    """
    if uploaded is None:
        raise _file_error("Choose a file to upload.")

    filename = _safe_filename(getattr(uploaded, "name", ""))
    extension = os.path.splitext(filename)[1].lower()
    if extension not in ALLOWED_EXTENSIONS:
        raise _file_error("Upload a PDF file.")

    declared = getattr(uploaded, "size", None)
    if declared is not None and declared > MAX_UPLOAD_BYTES:
        raise _file_error("This file is larger than 10 MB.")

    payload = _read_upload(uploaded)
    if len(payload) > MAX_UPLOAD_BYTES:
        raise _file_error("This file is larger than 10 MB.")
    if not payload.startswith(b"%PDF-"):
        raise _file_error("This PDF is unreadable.")

    return filename, ALLOWED_EXTENSIONS[extension], payload


def create_publication_from_upload(user, data: dict) -> Publication:
    """Create one draft, then store the PDF in the same transaction."""
    filename, content_type, payload = read_publication_pdf(data["file"])
    title = (data.get("title") or "").strip() or _title_from_filename(filename)
    summary = (data.get("summary") or "").strip()
    category = data.get("category") or PublicationCategory.POLICY
    if category not in PublicationCategory.values:
        raise ValidationError({"category": "Choose a category."})

    with transaction.atomic():
        publication = Publication.objects.create(
            title=title[:200],
            slug=allocate_slug(title),
            summary=summary[:400],
            body="",
            category=category,
            effective_on=data.get("effective_on"),
            status=PublicationStatus.DRAFT,
            created_by=user,
            updated_by=user,
            original_filename=filename,
            original_content_type=content_type,
            original_size=len(payload),
        )
        publication.original_file.save(filename, ContentFile(payload), save=True)
    return publication


def archive_publication(publication: Publication, actor) -> Publication:
    if publication.status == PublicationStatus.ARCHIVED:
        raise ValidationError({"status": "This publication is already archived."})
    publication.status = PublicationStatus.ARCHIVED
    publication.updated_by = actor
    publication.save(update_fields=["status", "updated_by", "updated_at"])
    return publication
