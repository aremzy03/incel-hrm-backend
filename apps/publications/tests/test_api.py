import io
import os
from unittest.mock import PropertyMock, patch

os.environ["AWS_STORAGE_BUCKET_NAME"] = ""

from django.contrib.auth import get_user_model
from django.core.files.uploadedfile import SimpleUploadedFile
from django.test import TestCase
from django.urls import reverse
from rest_framework import status
from rest_framework.test import APIClient

from apps.accounts.models import Role, RoleName, UserRole
from apps.publications.models import Publication, PublicationStatus
from apps.publications.storage import DISPOSITION_ATTACHMENT, PRESIGN_EXPIRES_SECONDS

User = get_user_model()


def make_pdf(text: str) -> bytes:
    safe = text.replace("\\", "\\\\").replace("(", "\\(").replace(")", "\\)")
    content = f"BT /F1 24 Tf 100 700 Td ({safe}) Tj ET\n".encode("ascii")
    objects = [
        b"<< /Type /Catalog /Pages 2 0 R >>",
        b"<< /Type /Pages /Kids [3 0 R] /Count 1 >>",
        b"<< /Type /Page /Parent 2 0 R /MediaBox [0 0 612 792] "
        b"/Contents 4 0 R /Resources << /Font << /F1 5 0 R >> >> >>",
        b"<< /Length %d >>\nstream\n" % len(content) + content + b"endstream",
        b"<< /Type /Font /Subtype /Type1 /BaseFont /Helvetica >>",
    ]
    out = io.BytesIO()
    out.write(b"%PDF-1.4\n")
    offsets = []
    for index, body in enumerate(objects, start=1):
        offsets.append(out.tell())
        out.write(f"{index} 0 obj\n".encode())
        out.write(body)
        out.write(b"\nendobj\n")
    xref = out.tell()
    out.write(f"xref\n0 {len(objects) + 1}\n".encode())
    out.write(b"0000000000 65535 f \n")
    for offset in offsets:
        out.write(f"{offset:010d} 00000 n \n".encode())
    out.write(
        (
            f"trailer\n<< /Size {len(objects) + 1} /Root 1 0 R >>\n"
            f"startxref\n{xref}\n%%EOF\n"
        ).encode()
    )
    return out.getvalue()


def uploaded(name, content, content_type):
    return SimpleUploadedFile(name, content, content_type=content_type)


def response_bytes(response) -> bytes:
    if getattr(response, "streaming_content", None) is not None:
        return b"".join(response.streaming_content)
    return response.content


def make_user(email, *, roles):
    user = User.objects.create_user(email=email, password="testpass123", first_name="Ada")
    for role_name in roles:
        role, _ = Role.objects.get_or_create(name=role_name)
        UserRole.objects.get_or_create(user=user, role=role)
    return user


class PublicationApiTests(TestCase):
    def setUp(self):
        self.client = APIClient()
        self.hr = make_user("hr@incel.test", roles=[RoleName.HR])
        self.employee = make_user("staff@incel.test", roles=[RoleName.EMPLOYEE])

    def tearDown(self):
        for publication in Publication.objects.all():
            if publication.original_file:
                publication.original_file.delete(save=False)
        super().tearDown()

    def _upload(self, user, file, **fields):
        payload = {"file": file}
        payload.update(fields)
        self.client.force_authenticate(user)
        return self.client.post(reverse("publication-upload"), payload, format="multipart")

    def _create(self, user, **overrides):
        payload = {
            "title": "Remote work",
            "summary": "Where people may work.",
            "body": "Staff may work from home two days a week.",
            "category": "policy",
        }
        payload.update(overrides)
        self.client.force_authenticate(user)
        return self.client.post(reverse("publication-list"), payload, format="json")

    def test_hr_creates_a_draft_staff_cannot_see(self):
        created = self._create(self.hr)
        self.assertEqual(created.status_code, status.HTTP_201_CREATED)
        self.assertEqual(created.data["status"], PublicationStatus.DRAFT)
        self.assertEqual(created.data["slug"], "remote-work")
        self.assertFalse(created.data["has_original"])
        self.assertIsNone(created.data["original_filename"])
        self.assertNotIn("original_file", created.data)

        self.client.force_authenticate(self.employee)
        listing = self.client.get(reverse("publication-list"))
        self.assertEqual(listing.status_code, status.HTTP_200_OK)
        self.assertEqual(listing.data, [])

        hidden = self.client.get(reverse("publication-detail", args=[created.data["id"]]))
        self.assertEqual(hidden.status_code, status.HTTP_404_NOT_FOUND)

    def test_employee_cannot_create(self):
        response = self._create(self.employee)
        self.assertEqual(response.status_code, status.HTTP_403_FORBIDDEN)

    def test_publish_requires_body_then_staff_can_read(self):
        created = self._create(self.hr, body="  ")
        self.assertEqual(created.status_code, status.HTTP_201_CREATED)
        publish = self.client.post(
            reverse("publication-publish", args=[created.data["id"]]),
            format="json",
        )
        self.assertEqual(publish.status_code, status.HTTP_400_BAD_REQUEST)

        self.client.patch(
            reverse("publication-detail", args=[created.data["id"]]),
            {"body": "The office opens at 8:00."},
            format="json",
        )
        publish = self.client.post(
            reverse("publication-publish", args=[created.data["id"]]),
            format="json",
        )
        self.assertEqual(publish.status_code, status.HTTP_200_OK)
        self.assertEqual(publish.data["status"], PublicationStatus.PUBLISHED)
        self.assertTrue(publish.data["published_at"])

        self.client.force_authenticate(self.employee)
        listing = self.client.get(reverse("publication-list"))
        self.assertEqual(len(listing.data), 1)
        self.assertEqual(listing.data[0]["title"], "Remote work")

    def test_archive_hides_the_document_from_staff(self):
        created = self._create(self.hr)
        self.client.post(reverse("publication-publish", args=[created.data["id"]]), format="json")
        archived = self.client.post(
            reverse("publication-archive", args=[created.data["id"]]),
            format="json",
        )
        self.assertEqual(archived.status_code, status.HTTP_200_OK)
        self.assertEqual(archived.data["status"], PublicationStatus.ARCHIVED)

        self.client.force_authenticate(self.employee)
        listing = self.client.get(reverse("publication-list"))
        self.assertEqual(listing.data, [])

    def test_editing_a_published_document_keeps_it_published(self):
        created = self._create(self.hr)
        self.client.post(reverse("publication-publish", args=[created.data["id"]]), format="json")
        updated = self.client.patch(
            reverse("publication-detail", args=[created.data["id"]]),
            {"body": "Staff may work from home three days a week.", "status": "draft"},
            format="json",
        )
        self.assertEqual(updated.status_code, status.HTTP_200_OK)
        self.assertEqual(updated.data["status"], PublicationStatus.PUBLISHED)
        self.assertIn("three days", updated.data["body"])
        self.assertEqual(
            Publication.objects.get(pk=created.data["id"]).slug,
            "remote-work",
        )

    def test_duplicate_titles_get_distinct_slugs(self):
        first = self._create(self.hr)
        second = self._create(self.hr)
        self.assertEqual(first.data["slug"], "remote-work")
        self.assertEqual(second.data["slug"], "remote-work-2")

    def test_staff_status_filter_cannot_reveal_drafts(self):
        self._create(self.hr)
        self.client.force_authenticate(self.employee)
        listing = self.client.get(reverse("publication-list"), {"status": "draft"})
        self.assertEqual(listing.data, [])

    def test_hr_uploads_a_pdf_and_can_publish_without_body(self):
        pdf = make_pdf("The notice board is by the lift.")
        created = self._upload(
            self.hr,
            uploaded("Remote work.pdf", pdf, "application/pdf"),
            effective_on="2026-04-01",
        )
        self.assertEqual(created.status_code, status.HTTP_201_CREATED, created.data)
        self.assertEqual(created.data["status"], PublicationStatus.DRAFT)
        self.assertEqual(created.data["title"], "Remote work")
        self.assertEqual(created.data["slug"], "remote-work")
        self.assertEqual(created.data["summary"], "")
        self.assertEqual(created.data["body"], "")
        self.assertEqual(created.data["category"], "policy")
        self.assertEqual(created.data["effective_on"], "2026-04-01")
        self.assertTrue(created.data["has_original"])
        self.assertEqual(created.data["original_filename"], "Remote work.pdf")
        self.assertNotIn("original_file", created.data)
        stored = Publication.objects.get(pk=created.data["id"])
        self.assertEqual(stored.original_file.read(), pdf)
        self.assertEqual(stored.original_content_type, "application/pdf")
        self.assertEqual(stored.original_size, len(pdf))

        publish = self.client.post(
            reverse("publication-publish", args=[created.data["id"]]),
            format="json",
        )
        self.assertEqual(publish.status_code, status.HTTP_200_OK, publish.data)
        self.assertEqual(publish.data["status"], PublicationStatus.PUBLISHED)

        word = self._upload(
            self.hr,
            uploaded(
                "handbook.docx",
                b"not a pdf",
                "application/vnd.openxmlformats-officedocument.wordprocessingml.document",
            ),
        )
        markdown = self._upload(
            self.hr,
            uploaded("notice.md", b"# Notice\n", "text/markdown"),
        )
        self.assertEqual(word.status_code, status.HTTP_400_BAD_REQUEST)
        self.assertEqual(markdown.status_code, status.HTTP_400_BAD_REQUEST)
        self.assertEqual(Publication.objects.count(), 1)

    def test_staff_cannot_upload_a_publication(self):
        response = self._upload(
            self.employee,
            uploaded("Remote work.pdf", make_pdf("Staff may work from home."), "application/pdf"),
        )
        self.assertEqual(response.status_code, status.HTTP_403_FORBIDDEN)
        self.assertEqual(Publication.objects.count(), 0)

    def test_upload_rejects_oversize_and_bad_extension(self):
        oversize = self._upload(
            self.hr,
            uploaded("big.pdf", b"%PDF-" + (b"a" * (10 * 1024 * 1024)), "application/pdf"),
        )
        self.assertEqual(oversize.status_code, status.HTTP_400_BAD_REQUEST)
        self.assertIn("10 MB", str(oversize.data))
        self.assertEqual(Publication.objects.count(), 0)

        rejected = self._upload(
            self.hr,
            uploaded("notes.txt", b"Not a publication.", "text/plain"),
        )
        self.assertEqual(rejected.status_code, status.HTTP_400_BAD_REQUEST)
        self.assertIn("PDF", str(rejected.data))
        self.assertEqual(Publication.objects.count(), 0)

    def test_upload_rejects_a_file_that_is_not_a_pdf(self):
        unreadable = self._upload(
            self.hr,
            uploaded("policy.pdf", b"not a pdf", "application/pdf"),
        )
        self.assertEqual(unreadable.status_code, status.HTTP_400_BAD_REQUEST)
        self.assertIn("unreadable", str(unreadable.data).lower())
        self.assertEqual(Publication.objects.count(), 0)

    def test_staff_can_download_a_published_original(self):
        content = make_pdf("The office opens at 8:00.")
        created = self._upload(
            self.hr,
            uploaded("Remote work.pdf", content, "application/pdf"),
            title="Remote work",
        )
        publish = self.client.post(
            reverse("publication-publish", args=[created.data["id"]]),
            format="json",
        )
        self.assertEqual(publish.status_code, status.HTTP_200_OK)
        self.assertTrue(publish.data["has_original"])

        self.client.force_authenticate(self.employee)
        original = self.client.get(reverse("publication-original", args=[created.data["id"]]))
        self.assertEqual(original.status_code, status.HTTP_200_OK)
        self.assertEqual(response_bytes(original), content)
        self.assertIn("attachment", original["Content-Disposition"])
        self.assertIn("Remote work.pdf", original["Content-Disposition"])
        self.assertTrue(original["Content-Type"].startswith("application/pdf"))

    def test_original_on_s3_returns_a_short_lived_url(self):
        created = self._upload(
            self.hr,
            uploaded("Remote work.pdf", make_pdf("Stored privately."), "application/pdf"),
            title="Remote work",
        )
        self.assertEqual(created.status_code, status.HTTP_201_CREATED)
        with (
            patch(
                "apps.publications.views.presign_publication_original_url",
                return_value="https://files.example/original",
            ) as presign,
            patch(
                "apps.publications.storage.PublicationStorage.uses_s3",
                new_callable=PropertyMock,
                return_value=True,
            ),
        ):
            original = self.client.get(
                reverse("publication-original", args=[created.data["id"]])
            )
        self.assertEqual(original.status_code, status.HTTP_200_OK)
        self.assertEqual(original.data["url"], "https://files.example/original")
        self.assertEqual(original.data["expires_in"], PRESIGN_EXPIRES_SECONDS)
        self.assertEqual(presign.call_args.kwargs["disposition"], DISPOSITION_ATTACHMENT)
        self.assertEqual(presign.call_args.kwargs["filename"], "Remote work.pdf")
        self.assertEqual(presign.call_args.kwargs["content_type"], "application/pdf")

    def test_stream_returns_the_pdf_bytes_even_when_s3_is_configured(self):
        content = make_pdf("Read this in the portal.")
        created = self._upload(
            self.hr,
            uploaded("Remote work.pdf", content, "application/pdf"),
            title="Remote work",
        )
        self.assertEqual(created.status_code, status.HTTP_201_CREATED)
        with patch(
            "apps.publications.storage.PublicationStorage.uses_s3",
            new_callable=PropertyMock,
            return_value=True,
        ):
            original = self.client.get(
                reverse("publication-original", args=[created.data["id"]]),
                {"stream": "1"},
            )
        self.assertEqual(original.status_code, status.HTTP_200_OK)
        self.assertEqual(response_bytes(original), content)
        self.assertIn("inline", original["Content-Disposition"])
        self.assertTrue(original["Content-Type"].startswith("application/pdf"))

    def test_staff_cannot_download_a_draft_original(self):
        created = self._upload(
            self.hr,
            uploaded("Remote work.pdf", make_pdf("Still a draft."), "application/pdf"),
        )
        self.assertEqual(created.status_code, status.HTTP_201_CREATED)
        self.client.force_authenticate(self.employee)
        hidden = self.client.get(reverse("publication-original", args=[created.data["id"]]))
        self.assertEqual(hidden.status_code, status.HTTP_404_NOT_FOUND)

    def test_original_is_not_found_when_publication_has_no_file(self):
        created = self._create(self.hr)
        missing = self.client.get(reverse("publication-original", args=[created.data["id"]]))
        self.assertEqual(missing.status_code, status.HTTP_404_NOT_FOUND)

    def test_editing_body_leaves_the_original_file_unchanged(self):
        content = make_pdf("Staff may work from home two days a week.")
        created = self._upload(
            self.hr,
            uploaded("Remote work.pdf", content, "application/pdf"),
            title="Remote work",
        )
        updated = self.client.patch(
            reverse("publication-detail", args=[created.data["id"]]),
            {
                "body": "Staff may work from home three days a week.",
                "original_filename": "hacked.pdf",
            },
            format="json",
        )
        self.assertEqual(updated.status_code, status.HTTP_200_OK)
        self.assertEqual(updated.data["body"], "Staff may work from home three days a week.")
        self.assertEqual(updated.data["original_filename"], "Remote work.pdf")
        self.assertTrue(updated.data["has_original"])

        original = self.client.get(reverse("publication-original", args=[created.data["id"]]))
        self.assertEqual(original.status_code, status.HTTP_200_OK)
        self.assertEqual(response_bytes(original), content)
        stored = Publication.objects.get(pk=created.data["id"])
        self.assertEqual(stored.original_file.read(), content)
        self.assertEqual(stored.original_size, len(content))
