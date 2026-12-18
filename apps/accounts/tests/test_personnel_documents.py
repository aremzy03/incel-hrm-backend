"""Staff profile documents, qualifications, and certifications."""

import importlib
import os
import shutil
from datetime import date
from pathlib import Path
from unittest.mock import PropertyMock, patch

from django.apps import apps as django_apps
from django.conf import settings
from django.contrib.auth import get_user_model
from django.core import mail
from django.core.files.uploadedfile import SimpleUploadedFile
from django.urls import reverse
from rest_framework import status
from rest_framework.test import APITestCase

from apps.accounts.models import (
    Certification,
    ConfirmationStatus,
    Department,
    PersonnelDocument,
    Qualification,
    Role,
    RoleName,
    UserRole,
)
from apps.accounts.personnel_completeness import compute_profile_completeness
from apps.accounts.storage import PRESIGN_EXPIRES_SECONDS, PersonnelDocumentStorage

User = get_user_model()

PDF_BYTES = b"%PDF-1.4\n1 0 obj\n<<>>\nendobj\ntrailer\n<<>>\n%%EOF\n"
JPEG_BYTES = b"\xff\xd8\xff\xe0" + b"\x00" * 16
PNG_BYTES = b"\x89PNG\r\n\x1a\n" + b"\x00" * 8
WEBP_BYTES = b"RIFF\x00\x00\x00\x00WEBP" + b"\x00" * 4


def ensure_role(name: str) -> Role:
    role, _ = Role.objects.get_or_create(name=name, defaults={"description": name})
    return role


def make_user(email, *, password="testpass123", roles=None, department=None, **extra):
    user = User.objects.create_user(email=email, password=password, **extra)
    if department is not None:
        user.department = department
        user.save(update_fields=["department", "updated_at"])
    for role_name in roles or []:
        UserRole.objects.get_or_create(user=user, role=ensure_role(role_name))
    return user


def uploaded(name, content, content_type):
    return SimpleUploadedFile(name, content, content_type=content_type)


def response_bytes(response):
    if getattr(response, "streaming", False):
        return b"".join(response.streaming_content)
    return response.content


class PersonnelDocumentAPITests(APITestCase):
    def setUp(self):
        # .env may point at S3. These tests exercise the local disk path.
        self._local_storage = patch(
            "apps.accounts.storage.personnel_document_bucket_name",
            return_value="",
        )
        self._local_storage.start()
        for model in (PersonnelDocument, Qualification, Certification):
            field = model._meta.get_field("file")
            if isinstance(field.storage, PersonnelDocumentStorage):
                field.storage._backend = None

        for role_name in (
            RoleName.EMPLOYEE,
            RoleName.HR,
            RoleName.LINE_MANAGER,
            RoleName.SUPERVISOR,
            RoleName.TEAM_LEAD,
            RoleName.EXECUTIVE_DIRECTOR,
            RoleName.MANAGING_DIRECTOR,
        ):
            ensure_role(role_name)

        self.sales = Department.objects.get_or_create(name="Sales Documents")[0]
        self.hr_dept = Department.objects.get_or_create(name="Human Resources (HR)")[0]
        self.employee = make_user(
            "docs-employee@example.com",
            roles=[RoleName.EMPLOYEE],
            department=self.sales,
            first_name="Ada",
            last_name="Lovelace",
            confirmation_status=ConfirmationStatus.PENDING,
        )
        self.other_employee = make_user(
            "docs-other@example.com",
            roles=[RoleName.EMPLOYEE],
            department=self.sales,
        )
        self.hr = make_user(
            "docs-hr@example.com",
            roles=[RoleName.HR],
            department=self.hr_dept,
            first_name="Helen",
            last_name="Rose",
        )
        self.line_manager = make_user(
            "docs-lm@example.com",
            roles=[RoleName.LINE_MANAGER],
            department=self.sales,
        )
        self.supervisor = make_user(
            "docs-supervisor@example.com",
            roles=[RoleName.SUPERVISOR],
            department=self.sales,
        )
        self.team_lead = make_user(
            "docs-lead@example.com",
            roles=[RoleName.TEAM_LEAD],
            department=self.sales,
        )
        self.executive = make_user(
            "docs-ed@example.com",
            roles=[RoleName.EXECUTIVE_DIRECTOR],
            first_name="Eden",
            last_name="Director",
        )
        self.managing = make_user(
            "docs-md@example.com",
            roles=[RoleName.MANAGING_DIRECTOR],
            first_name="Morgan",
            last_name="Director",
        )

    def tearDown(self):
        self._local_storage.stop()
        for model in (PersonnelDocument, Qualification, Certification):
            field = model._meta.get_field("file")
            if isinstance(field.storage, PersonnelDocumentStorage):
                field.storage._backend = None
        root = Path(settings.BASE_DIR) / "media" / "personnel-documents"
        if root.exists():
            shutil.rmtree(root)

    def _documents(self, user_id):
        return reverse("user-personnel-documents", kwargs={"user_id": str(user_id)})

    def _document(self, user_id, document_id):
        return reverse(
            "user-personnel-document-detail",
            kwargs={"user_id": str(user_id), "document_id": str(document_id)},
        )

    def _document_link(self, user_id, document_id):
        return reverse(
            "user-personnel-document-link",
            kwargs={"user_id": str(user_id), "document_id": str(document_id)},
        )

    def _qualifications(self, user_id):
        return reverse("user-qualifications", kwargs={"user_id": str(user_id)})

    def _qualification(self, user_id, row_id):
        return reverse(
            "user-qualification-detail",
            kwargs={"user_id": str(user_id), "qualification_id": str(row_id)},
        )

    def _qualification_file(self, user_id, row_id):
        return reverse(
            "user-qualification-file",
            kwargs={"user_id": str(user_id), "qualification_id": str(row_id)},
        )

    def _qualification_link(self, user_id, row_id):
        return reverse(
            "user-qualification-file-link",
            kwargs={"user_id": str(user_id), "qualification_id": str(row_id)},
        )

    def _certifications(self, user_id):
        return reverse("user-certifications", kwargs={"user_id": str(user_id)})

    def _certification(self, user_id, row_id):
        return reverse(
            "user-certification-detail",
            kwargs={"user_id": str(user_id), "certification_id": str(row_id)},
        )

    def _certification_file(self, user_id, row_id):
        return reverse(
            "user-certification-file",
            kwargs={"user_id": str(user_id), "certification_id": str(row_id)},
        )

    def _certification_link(self, user_id, row_id):
        return reverse(
            "user-certification-file-link",
            kwargs={"user_id": str(user_id), "certification_id": str(row_id)},
        )

    def _pdf(self, name="cv.pdf"):
        return uploaded(name, PDF_BYTES, "application/pdf")

    def _upload_document(self, user, owner, *, category, upload=None):
        self.client.force_authenticate(user=user)
        return self.client.post(
            self._documents(owner.id),
            {"file": upload or self._pdf(), "category": category},
            format="multipart",
        )

    def test_owner_uploads_lists_links_and_deletes_nysc_and_proof(self):
        biodata = self._upload_document(
            self.employee,
            self.employee,
            category="NYSC",
            upload=uploaded("records/nysc.pdf", PDF_BYTES, "application/pdf"),
        )
        self.assertEqual(biodata.status_code, status.HTTP_201_CREATED, biodata.data)
        self.assertEqual(biodata.data["category"], "NYSC")
        self.assertEqual(biodata.data["original_filename"], "nysc.pdf")
        self.assertEqual(biodata.data["content_type"], "application/pdf")
        self.assertEqual(biodata.data["size"], len(PDF_BYTES))
        self.assertEqual(biodata.data["uploaded_by"]["id"], str(self.employee.id))
        self.assertNotIn("url", biodata.data)
        self.assertNotIn("file", biodata.data)
        self.assertEqual(mail.outbox, [])

        stored = PersonnelDocument.objects.get(id=biodata.data["id"])
        self.assertTrue(stored.file.name.endswith(".pdf"))
        self.assertNotIn("nysc.pdf", stored.file.name)
        self.assertIn("personnel-documents", stored.file.path)
        self.assertNotIn(stored.file.name, str(biodata.data))
        self.assertTrue(os.path.exists(stored.file.path))
        biodata_path = stored.file.path

        other = self._upload_document(
            self.employee,
            self.employee,
            category="PROOF_OF_ADDRESS",
            upload=uploaded("note.png", PNG_BYTES, "image/png"),
        )
        self.assertEqual(other.status_code, status.HTTP_201_CREATED, other.data)
        self.assertEqual(other.data["original_filename"], "note.png")
        self.assertEqual(other.data["content_type"], "image/png")

        listed = self.client.get(self._documents(self.employee.id))
        self.assertEqual(listed.status_code, status.HTTP_200_OK, listed.data)
        self.assertIsInstance(listed.data, list)
        self.assertEqual(
            {row["category"] for row in listed.data},
            {"NYSC", "PROOF_OF_ADDRESS"},
        )
        biodata_only = self.client.get(
            self._documents(self.employee.id),
            {"category": "nysc"},
        )
        self.assertEqual(len(biodata_only.data), 1)
        self.assertEqual(biodata_only.data[0]["id"], biodata.data["id"])

        link = self.client.post(
            self._document_link(self.employee.id, biodata.data["id"]),
            {"disposition": "inline"},
            format="json",
        )
        self.assertEqual(link.status_code, status.HTTP_200_OK)
        self.assertEqual(response_bytes(link), PDF_BYTES)
        self.assertIn("inline", link["Content-Disposition"])
        self.assertIn("nysc.pdf", link["Content-Disposition"])
        self.assertTrue(link["Content-Type"].startswith("application/pdf"))

        download = self.client.post(
            self._document_link(self.employee.id, biodata.data["id"]),
            {"disposition": "attachment"},
            format="json",
        )
        self.assertEqual(download.status_code, status.HTTP_200_OK)
        self.assertIn("attachment", download["Content-Disposition"])

        removed = self.client.delete(self._document(self.employee.id, biodata.data["id"]))
        self.assertEqual(removed.status_code, status.HTTP_204_NO_CONTENT)
        self.assertFalse(PersonnelDocument.objects.filter(id=biodata.data["id"]).exists())
        self.assertFalse(os.path.exists(biodata_path))
        self.assertTrue(PersonnelDocument.objects.filter(id=other.data["id"]).exists())

    def test_allowed_image_types_upload(self):
        self.client.force_authenticate(user=self.employee)
        for name, content, content_type in (
            ("photo.jpg", JPEG_BYTES, "image/jpeg"),
            ("photo.png", PNG_BYTES, "image/png"),
            ("photo.webp", WEBP_BYTES, "image/webp"),
        ):
            created = self._upload_document(
                self.employee,
                self.employee,
                category="NYSC",
                upload=uploaded(name, content, content_type),
            )
            self.assertEqual(created.status_code, status.HTTP_201_CREATED, created.data)
            self.assertEqual(created.data["content_type"], content_type)

    def test_eleventh_file_oversize_and_bad_type_are_rejected(self):
        self.client.force_authenticate(user=self.employee)
        for index in range(10):
            created = self._upload_document(
                self.employee,
                self.employee,
                category="NYSC",
                upload=self._pdf(f"file-{index}.pdf"),
            )
            self.assertEqual(created.status_code, status.HTTP_201_CREATED, created.data)

        eleventh = self._upload_document(
            self.employee,
            self.employee,
            category="NYSC",
            upload=self._pdf("eleven.pdf"),
        )
        self.assertEqual(eleventh.status_code, status.HTTP_400_BAD_REQUEST)
        self.assertIn("file", eleventh.data)
        self.assertEqual(
            PersonnelDocument.objects.filter(
                employee=self.employee,
                category="NYSC",
            ).count(),
            10,
        )
        other = self._upload_document(
            self.employee,
            self.employee,
            category="PROOF_OF_ADDRESS",
            upload=self._pdf("still-ok.pdf"),
        )
        self.assertEqual(other.status_code, status.HTTP_201_CREATED, other.data)

        oversize = self._upload_document(
            self.employee,
            self.employee,
            category="PROOF_OF_ADDRESS",
            upload=uploaded(
                "big.pdf",
                b"%PDF" + (b"x" * (5 * 1024 * 1024)),
                "application/pdf",
            ),
        )
        self.assertEqual(oversize.status_code, status.HTTP_400_BAD_REQUEST)
        self.assertIn("file", oversize.data)

        bad_type = self._upload_document(
            self.employee,
            self.employee,
            category="PROOF_OF_ADDRESS",
            upload=uploaded("notes.txt", b"hello", "text/plain"),
        )
        self.assertEqual(bad_type.status_code, status.HTTP_400_BAD_REQUEST)
        self.assertIn("file", bad_type.data)

        mismatched = self._upload_document(
            self.employee,
            self.employee,
            category="PROOF_OF_ADDRESS",
            upload=uploaded("photo.pdf", PNG_BYTES, "application/pdf"),
        )
        self.assertEqual(mismatched.status_code, status.HTTP_400_BAD_REQUEST)

        credentials = self._upload_document(
            self.employee,
            self.employee,
            category="CREDENTIALS",
            upload=self._pdf(),
        )
        self.assertEqual(credentials.status_code, status.HTTP_400_BAD_REQUEST)
        self.assertIn("category", credentials.data)
        self.assertEqual(
            PersonnelDocument.objects.filter(employee=self.employee, category="PROOF_OF_ADDRESS").count(),
            1,
        )

    def test_passport_replaces_rejects_pdf_and_is_visible_to_colleagues(self):
        first = self._upload_document(
            self.employee,
            self.employee,
            category="PASSPORT",
            upload=uploaded("first.jpg", JPEG_BYTES, "image/jpeg"),
        )
        self.assertEqual(first.status_code, status.HTTP_201_CREATED, first.data)
        first_path = PersonnelDocument.objects.get(id=first.data["id"]).file.path

        second = self._upload_document(
            self.employee,
            self.employee,
            category="PASSPORT",
            upload=uploaded("second.png", PNG_BYTES, "image/png"),
        )
        self.assertEqual(second.status_code, status.HTTP_201_CREATED, second.data)
        self.assertEqual(second.data["id"], first.data["id"])
        self.assertEqual(second.data["original_filename"], "second.png")
        self.assertEqual(
            PersonnelDocument.objects.filter(
                employee=self.employee,
                category="PASSPORT",
            ).count(),
            1,
        )
        self.assertFalse(os.path.exists(first_path))

        pdf = self._upload_document(
            self.employee,
            self.employee,
            category="PASSPORT",
            upload=self._pdf("passport.pdf"),
        )
        self.assertEqual(pdf.status_code, status.HTTP_400_BAD_REQUEST)
        self.assertIn("file", pdf.data)
        self.assertEqual(
            PersonnelDocument.objects.get(id=first.data["id"]).original_filename,
            "second.png",
        )

        self.client.force_authenticate(user=self.line_manager)
        photo = self.client.get(
            reverse("user-passport", kwargs={"user_id": str(self.employee.id)})
        )
        self.assertEqual(photo.status_code, status.HTTP_200_OK)
        self.assertTrue(photo["Content-Type"].startswith("image/png"))
        self.assertEqual(response_bytes(photo), PNG_BYTES)
        self.assertEqual(photo["Cache-Control"], "private, no-store")
        hidden = self.client.get(self._documents(self.employee.id))
        self.assertEqual(hidden.status_code, status.HTTP_403_FORBIDDEN)

        self.client.force_authenticate(user=self.employee)
        missing = self.client.get(
            reverse("user-passport", kwargs={"user_id": str(self.line_manager.id)})
        )
        self.assertEqual(missing.status_code, status.HTTP_404_NOT_FOUND)

    def test_proof_of_address_replaces_and_next_of_kin_stops_at_two(self):
        first = self._upload_document(
            self.employee,
            self.employee,
            category="PROOF_OF_ADDRESS",
            upload=self._pdf("bill-old.pdf"),
        )
        self.assertEqual(first.status_code, status.HTTP_201_CREATED, first.data)
        first_path = PersonnelDocument.objects.get(id=first.data["id"]).file.path
        second = self._upload_document(
            self.employee,
            self.employee,
            category="PROOF_OF_ADDRESS",
            upload=self._pdf("bill-new.pdf"),
        )
        self.assertEqual(second.status_code, status.HTTP_201_CREATED, second.data)
        self.assertEqual(second.data["id"], first.data["id"])
        self.assertEqual(second.data["original_filename"], "bill-new.pdf")
        self.assertFalse(os.path.exists(first_path))
        self.assertEqual(
            PersonnelDocument.objects.filter(
                employee=self.employee,
                category="PROOF_OF_ADDRESS",
            ).count(),
            1,
        )

        for index in range(2):
            created = self._upload_document(
                self.employee,
                self.employee,
                category="NEXT_OF_KIN",
                upload=self._pdf(f"kin-{index}.pdf"),
            )
            self.assertEqual(created.status_code, status.HTTP_201_CREATED, created.data)
        third = self._upload_document(
            self.employee,
            self.employee,
            category="NEXT_OF_KIN",
            upload=self._pdf("kin-2.pdf"),
        )
        self.assertEqual(third.status_code, status.HTTP_400_BAD_REQUEST)
        self.assertIn("file", third.data)
        self.assertEqual(
            PersonnelDocument.objects.filter(
                employee=self.employee,
                category="NEXT_OF_KIN",
            ).count(),
            2,
        )

    def test_s3_link_returns_a_short_lived_url_and_does_not_store_it(self):
        created = self._upload_document(self.employee, self.employee, category="NYSC")
        self.assertEqual(created.status_code, status.HTTP_201_CREATED, created.data)
        with (
            patch(
                "apps.accounts.document_views.presign_personnel_document_url",
                return_value="https://files.example/personnel",
            ) as presign,
            patch(
                "apps.accounts.storage.PersonnelDocumentStorage.uses_s3",
                new_callable=PropertyMock,
                return_value=True,
            ),
        ):
            link = self.client.post(
                self._document_link(self.employee.id, created.data["id"]),
                {"disposition": "attachment"},
                format="json",
            )
        self.assertEqual(link.status_code, status.HTTP_200_OK, getattr(link, "data", link.content))
        self.assertEqual(link.data["url"], "https://files.example/personnel")
        self.assertEqual(link.data["expires_in"], PRESIGN_EXPIRES_SECONDS)
        self.assertEqual(presign.call_args.kwargs["disposition"], "attachment")
        self.assertEqual(presign.call_args.kwargs["filename"], "cv.pdf")
        self.assertEqual(presign.call_args.kwargs["content_type"], "application/pdf")
        self.assertEqual(presign.call_args.kwargs["expires_in"], PRESIGN_EXPIRES_SECONDS)
        stored = PersonnelDocument.objects.get(id=created.data["id"])
        self.assertNotIn("url", stored.file.name)
        self.assertEqual(mail.outbox, [])

    def test_qualification_file_replace_remove_and_row_delete(self):
        before = compute_profile_completeness(self.employee)
        self.client.force_authenticate(user=self.employee)
        created = self.client.post(
            self._qualifications(self.employee.id),
            {
                "school": "UNILAG",
                "course": "Law",
                "degree": "LL.B",
                "grade": "Second Class",
                "start_date": "2012-09-01",
                "end_date": "2016-07-01",
            },
            format="json",
        )
        self.assertEqual(created.status_code, status.HTTP_201_CREATED, created.data)
        self.assertIsNone(created.data["file"])
        self.assertNotIn("url", str(created.data))
        row_id = created.data["id"]
        self.employee.refresh_from_db()
        self.assertGreater(self.employee.completeness_score, before)

        first = self.client.post(
            self._qualification_file(self.employee.id, row_id),
            {"file": uploaded("degree.pdf", PDF_BYTES, "application/pdf")},
            format="multipart",
        )
        self.assertEqual(first.status_code, status.HTTP_201_CREATED, first.data)
        self.assertEqual(first.data["file"]["original_filename"], "degree.pdf")
        self.assertEqual(first.data["file"]["uploaded_by"]["email"], self.employee.email)
        self.assertNotIn("url", first.data["file"])
        stored = Qualification.objects.get(id=row_id)
        first_path = stored.file.path
        self.assertTrue(os.path.exists(first_path))
        self.assertNotIn("degree.pdf", stored.file.name)

        replacement = b"%PDF-1.4\nreplacement\n"
        second = self.client.post(
            self._qualification_file(self.employee.id, row_id),
            {"file": uploaded("degree-v2.pdf", replacement, "application/pdf")},
            format="multipart",
        )
        self.assertEqual(second.status_code, status.HTTP_200_OK, second.data)
        self.assertEqual(second.data["file"]["original_filename"], "degree-v2.pdf")
        stored.refresh_from_db()
        self.assertFalse(os.path.exists(first_path))
        second_path = stored.file.path
        self.assertTrue(os.path.exists(second_path))
        self.assertNotEqual(first_path, second_path)
        self.assertEqual(Qualification.objects.filter(employee=self.employee).count(), 1)

        cleared = self.client.delete(self._qualification_file(self.employee.id, row_id))
        self.assertEqual(cleared.status_code, status.HTTP_204_NO_CONTENT)
        self.assertFalse(os.path.exists(second_path))
        stored.refresh_from_db()
        self.assertTrue(Qualification.objects.filter(id=row_id).exists())
        self.assertFalse(stored.file)
        self.assertEqual(stored.school, "UNILAG")
        listed = self.client.get(self._qualifications(self.employee.id))
        self.assertEqual(listed.data[0]["file"], None)

        again = self.client.post(
            self._qualification_file(self.employee.id, row_id),
            {"file": self._pdf("final.pdf")},
            format="multipart",
        )
        self.assertEqual(again.status_code, status.HTTP_201_CREATED, again.data)
        stored.refresh_from_db()
        final_path = stored.file.path
        self.assertTrue(os.path.exists(final_path))

        deleted = self.client.delete(self._qualification(self.employee.id, row_id))
        self.assertEqual(deleted.status_code, status.HTTP_204_NO_CONTENT)
        self.assertFalse(Qualification.objects.filter(id=row_id).exists())
        self.assertFalse(os.path.exists(final_path))

    def test_qualification_without_school_is_rejected(self):
        self.client.force_authenticate(user=self.employee)
        missing = self.client.post(
            self._qualifications(self.employee.id),
            {"course": "Law"},
            format="json",
        )
        self.assertEqual(missing.status_code, status.HTTP_400_BAD_REQUEST)
        self.assertIn("school", missing.data)

        blank = self.client.post(
            self._qualifications(self.employee.id),
            {"school": "   "},
            format="json",
        )
        self.assertEqual(blank.status_code, status.HTTP_400_BAD_REQUEST)
        self.assertIn("school", blank.data)
        self.assertFalse(Qualification.objects.filter(employee=self.employee).exists())

        created = self.client.post(
            self._qualifications(self.employee.id),
            {"school": "UNILAG"},
            format="json",
        )
        self.assertEqual(created.status_code, status.HTTP_201_CREATED, created.data)
        cleared = self.client.patch(
            self._qualification(self.employee.id, created.data["id"]),
            {"school": ""},
            format="json",
        )
        self.assertEqual(cleared.status_code, status.HTTP_400_BAD_REQUEST)
        self.assertIn("school", cleared.data)
        self.assertEqual(Qualification.objects.get(id=created.data["id"]).school, "UNILAG")

    def test_certification_without_institution_is_rejected(self):
        self.client.force_authenticate(user=self.employee)
        missing = self.client.post(
            self._certifications(self.employee.id),
            {"course": "PMP", "issuing_body": "PMI"},
            format="json",
        )
        self.assertEqual(missing.status_code, status.HTTP_400_BAD_REQUEST)
        self.assertIn("institution", missing.data)
        blank = self.client.post(
            self._certifications(self.employee.id),
            {"institution": ""},
            format="json",
        )
        self.assertEqual(blank.status_code, status.HTTP_400_BAD_REQUEST)
        self.assertFalse(Certification.objects.filter(employee=self.employee).exists())

        created = self.client.post(
            self._certifications(self.employee.id),
            {
                "institution": "PMI",
                "course": "PMP",
                "issuing_body": "PMI",
                "license_number": "PMP-1",
                "start_date": "2020-01-01",
                "end_date": "2023-01-01",
            },
            format="json",
        )
        self.assertEqual(created.status_code, status.HTTP_201_CREATED, created.data)
        self.assertIsNone(created.data["file"])
        self.assertEqual(created.data["license_number"], "PMP-1")

    def test_row_caps_are_ten(self):
        self.client.force_authenticate(user=self.employee)
        for index in range(10):
            created = self.client.post(
                self._qualifications(self.employee.id),
                {"school": f"School {index}"},
                format="json",
            )
            self.assertEqual(created.status_code, status.HTTP_201_CREATED, created.data)
        extra_qualification = self.client.post(
            self._qualifications(self.employee.id),
            {"school": "School 11"},
            format="json",
        )
        self.assertEqual(extra_qualification.status_code, status.HTTP_400_BAD_REQUEST)
        self.assertEqual(Qualification.objects.filter(employee=self.employee).count(), 10)

        for index in range(10):
            created = self.client.post(
                self._certifications(self.employee.id),
                {"institution": f"Institute {index}"},
                format="json",
            )
            self.assertEqual(created.status_code, status.HTTP_201_CREATED, created.data)
        extra_certification = self.client.post(
            self._certifications(self.employee.id),
            {"institution": "Institute 11"},
            format="json",
        )
        self.assertEqual(extra_certification.status_code, status.HTTP_400_BAD_REQUEST)
        self.assertEqual(Certification.objects.filter(employee=self.employee).count(), 10)

    def test_hr_can_manage_another_users_records(self):
        document = self._upload_document(
            self.hr,
            self.employee,
            category="NYSC",
            upload=self._pdf("hr-biodata.pdf"),
        )
        self.assertEqual(document.status_code, status.HTTP_201_CREATED, document.data)
        self.assertEqual(document.data["uploaded_by"]["id"], str(self.hr.id))

        qualification = self.client.post(
            self._qualifications(self.employee.id),
            {"school": "UI", "degree": "B.Sc"},
            format="json",
        )
        self.assertEqual(qualification.status_code, status.HTTP_201_CREATED, qualification.data)
        attached = self.client.post(
            self._qualification_file(self.employee.id, qualification.data["id"]),
            {"file": self._pdf("transcript.pdf")},
            format="multipart",
        )
        self.assertEqual(attached.status_code, status.HTTP_201_CREATED, attached.data)
        self.assertEqual(attached.data["file"]["uploaded_by"]["id"], str(self.hr.id))

        certification = self.client.post(
            self._certifications(self.employee.id),
            {"institution": "CISCO"},
            format="json",
        )
        self.assertEqual(certification.status_code, status.HTTP_201_CREATED, certification.data)

        listed = self.client.get(self._documents(self.employee.id))
        self.assertEqual(listed.status_code, status.HTTP_200_OK)
        self.assertEqual(len(listed.data), 1)

        removed = self.client.delete(self._document(self.employee.id, document.data["id"]))
        self.assertEqual(removed.status_code, status.HTTP_204_NO_CONTENT)
        self.assertFalse(PersonnelDocument.objects.filter(id=document.data["id"]).exists())

    def test_directors_can_list_and_link_but_not_write_someone_elses_records(self):
        document = self._upload_document(self.employee, self.employee, category="NYSC")
        self.assertEqual(document.status_code, status.HTTP_201_CREATED, document.data)
        other = self._upload_document(self.employee, self.employee, category="PROOF_OF_ADDRESS")
        qualification = self.client.post(
            self._qualifications(self.employee.id),
            {"school": "UNILAG"},
            format="json",
        )
        self.client.post(
            self._qualification_file(self.employee.id, qualification.data["id"]),
            {"file": self._pdf("qual.pdf")},
            format="multipart",
        )
        certification = self.client.post(
            self._certifications(self.employee.id),
            {"institution": "PMI"},
            format="json",
        )
        self.client.post(
            self._certification_file(self.employee.id, certification.data["id"]),
            {"file": self._pdf("cert.pdf")},
            format="multipart",
        )
        stored_document = PersonnelDocument.objects.get(id=document.data["id"])
        document_path = stored_document.file.path

        for director in (self.executive, self.managing):
            self.client.force_authenticate(user=director)
            documents = self.client.get(self._documents(self.employee.id))
            qualifications = self.client.get(self._qualifications(self.employee.id))
            certifications = self.client.get(self._certifications(self.employee.id))
            self.assertEqual(documents.status_code, status.HTTP_200_OK, documents.data)
            self.assertEqual(len(documents.data), 2)
            self.assertEqual(qualifications.status_code, status.HTTP_200_OK, qualifications.data)
            self.assertEqual(certifications.status_code, status.HTTP_200_OK, certifications.data)

            for link_url in (
                self._document_link(self.employee.id, document.data["id"]),
                self._qualification_link(self.employee.id, qualification.data["id"]),
                self._certification_link(self.employee.id, certification.data["id"]),
            ):
                link = self.client.post(link_url, {"disposition": "inline"}, format="json")
                self.assertEqual(link.status_code, status.HTTP_200_OK, getattr(link, "data", None))
                self.assertIn(PDF_BYTES, response_bytes(link))

            writes = [
                self.client.post(
                    self._documents(self.employee.id),
                    {"file": self._pdf("nope.pdf"), "category": "NYSC"},
                    format="multipart",
                ),
                self.client.delete(self._document(self.employee.id, other.data["id"])),
                self.client.post(
                    self._qualifications(self.employee.id),
                    {"school": "Blocked"},
                    format="json",
                ),
                self.client.patch(
                    self._qualification(self.employee.id, qualification.data["id"]),
                    {"course": "Blocked"},
                    format="json",
                ),
                self.client.delete(self._qualification(self.employee.id, qualification.data["id"])),
                self.client.post(
                    self._qualification_file(self.employee.id, qualification.data["id"]),
                    {"file": self._pdf("blocked.pdf")},
                    format="multipart",
                ),
                self.client.delete(
                    self._qualification_file(self.employee.id, qualification.data["id"])
                ),
                self.client.post(
                    self._certifications(self.employee.id),
                    {"institution": "Blocked"},
                    format="json",
                ),
                self.client.delete(
                    self._certification(self.employee.id, certification.data["id"])
                ),
                self.client.post(
                    self._certification_file(self.employee.id, certification.data["id"]),
                    {"file": self._pdf("blocked-cert.pdf")},
                    format="multipart",
                ),
                self.client.delete(
                    self._certification_file(self.employee.id, certification.data["id"])
                ),
            ]
            for response in writes:
                self.assertEqual(response.status_code, status.HTTP_403_FORBIDDEN, response.data)

        self.assertTrue(os.path.exists(document_path))
        self.assertEqual(
            Qualification.objects.get(id=qualification.data["id"]).school,
            "UNILAG",
        )
        self.assertTrue(PersonnelDocument.objects.filter(id=other.data["id"]).exists())

        self.client.force_authenticate(user=self.executive)
        own = self._upload_document(
            self.executive,
            self.executive,
            category="NYSC",
            upload=self._pdf("own.pdf"),
        )
        self.assertEqual(own.status_code, status.HTTP_201_CREATED, own.data)
        own_qualification = self.client.post(
            self._qualifications(self.executive.id),
            {"school": "Director School"},
            format="json",
        )
        self.assertEqual(own_qualification.status_code, status.HTTP_201_CREATED, own_qualification.data)

    def test_line_manager_supervisor_team_lead_and_other_staff_are_forbidden(self):
        document = self._upload_document(self.employee, self.employee, category="PROOF_OF_ADDRESS")
        self.client.force_authenticate(user=self.employee)
        qualification = self.client.post(
            self._qualifications(self.employee.id),
            {"school": "UNILAG"},
            format="json",
        )
        for actor in (self.line_manager, self.supervisor, self.team_lead, self.other_employee):
            self.client.force_authenticate(user=actor)
            responses = [
                self.client.get(self._documents(self.employee.id)),
                self.client.get(self._qualifications(self.employee.id)),
                self.client.get(self._certifications(self.employee.id)),
                self.client.post(
                    self._document_link(self.employee.id, document.data["id"]),
                    {"disposition": "inline"},
                    format="json",
                ),
                self.client.post(
                    self._documents(self.employee.id),
                    {"file": self._pdf(), "category": "NYSC"},
                    format="multipart",
                ),
                self.client.post(
                    self._qualifications(self.employee.id),
                    {"school": "Nope"},
                    format="json",
                ),
            ]
            for response in responses:
                self.assertEqual(
                    response.status_code,
                    status.HTTP_403_FORBIDDEN,
                    f"{actor.email} {response.data}",
                )

        self.client.force_authenticate(user=self.line_manager)
        own = self._upload_document(self.line_manager, self.line_manager, category="NYSC")
        self.assertEqual(own.status_code, status.HTTP_201_CREATED, own.data)
        self.assertTrue(Qualification.objects.filter(id=qualification.data["id"]).exists())

    def test_directors_still_cannot_patch_confirmation_status(self):
        personnel = reverse(
            "user-personnel-detail",
            kwargs={"user_id": str(self.employee.id)},
        )
        for director in (self.executive, self.managing):
            self.client.force_authenticate(user=director)
            response = self.client.patch(
                personnel,
                {
                    "confirmation_status": ConfirmationStatus.CONFIRMED,
                    "confirmation_date": "2024-01-15",
                },
                format="json",
            )
            self.assertEqual(response.status_code, status.HTTP_403_FORBIDDEN)
        self.employee.refresh_from_db()
        self.assertEqual(self.employee.confirmation_status, ConfirmationStatus.PENDING)
        self.assertIsNone(self.employee.confirmation_date)

    def test_unauthenticated_requests_are_rejected(self):
        response = self.client.get(self._documents(self.employee.id))
        self.assertEqual(response.status_code, status.HTTP_401_UNAUTHORIZED)

    def test_row_from_another_user_is_not_found_on_this_path(self):
        self.client.force_authenticate(user=self.employee)
        created = self.client.post(
            self._qualifications(self.employee.id),
            {"school": "UNILAG"},
            format="json",
        )
        self.client.force_authenticate(user=self.hr)
        missing = self.client.patch(
            self._qualification(self.other_employee.id, created.data["id"]),
            {"course": "Moved"},
            format="json",
        )
        self.assertEqual(missing.status_code, status.HTTP_404_NOT_FOUND)
        self.assertEqual(Qualification.objects.get(id=created.data["id"]).school, "UNILAG")


class LegacyQualificationMigrationTests(APITestCase):
    def test_blank_school_and_blank_institution_copy_into_one_row_without_a_file(self):
        ensure_role(RoleName.EMPLOYEE)
        user = make_user(
            "legacy-docs@example.com",
            roles=[RoleName.EMPLOYEE],
        )
        user.qualification_school = ""
        user.qualification_course = "Law"
        user.qualification_degree = ""
        user.qualification_grade = ""
        user.qualification_start_date = None
        user.qualification_end_date = None
        user.certification_institution = ""
        user.certification_course = "PMP"
        user.certification_issuing_body = ""
        user.certification_license_number = ""
        user.certification_start_date = None
        user.certification_end_date = None
        user.save()

        dated = make_user("legacy-date@example.com", roles=[RoleName.EMPLOYEE])
        dated.qualification_start_date = date(2010, 1, 1)
        dated.save(update_fields=["qualification_start_date", "updated_at"])

        untouched = make_user("legacy-empty@example.com", roles=[RoleName.EMPLOYEE])

        migration = importlib.import_module(
            "apps.accounts.migrations.0017_personnel_profile_documents"
        )
        migration.copy_legacy_qualification_and_certification(django_apps, None)

        qualification = Qualification.objects.get(employee=user)
        self.assertEqual(qualification.school, "")
        self.assertEqual(qualification.course, "Law")
        self.assertFalse(qualification.file)
        self.assertEqual(qualification.original_filename, "")
        self.assertIsNone(qualification.uploaded_by)

        certification = Certification.objects.get(employee=user)
        self.assertEqual(certification.institution, "")
        self.assertEqual(certification.course, "PMP")
        self.assertFalse(certification.file)

        dated_row = Qualification.objects.get(employee=dated)
        self.assertEqual(dated_row.school, "")
        self.assertEqual(dated_row.start_date, date(2010, 1, 1))
        self.assertFalse(dated_row.file)
        self.assertFalse(Certification.objects.filter(employee=dated).exists())
        self.assertFalse(Qualification.objects.filter(employee=untouched).exists())
        self.assertFalse(Certification.objects.filter(employee=untouched).exists())

        user.refresh_from_db()
        self.assertEqual(user.qualification_course, "Law")
        self.assertEqual(user.qualification_school, "")

        self.client.force_authenticate(user=user)
        rejected = self.client.patch(
            reverse(
                "user-qualification-detail",
                kwargs={"user_id": str(user.id), "qualification_id": str(qualification.id)},
            ),
            {"course": "Jurisprudence"},
            format="json",
        )
        self.assertEqual(rejected.status_code, status.HTTP_400_BAD_REQUEST)
        self.assertIn("school", rejected.data)
        qualification.refresh_from_db()
        self.assertEqual(qualification.course, "Law")
        self.assertEqual(qualification.school, "")

        rejected_cert = self.client.patch(
            reverse(
                "user-certification-detail",
                kwargs={"user_id": str(user.id), "certification_id": str(certification.id)},
            ),
            {"license_number": "ABC"},
            format="json",
        )
        self.assertEqual(rejected_cert.status_code, status.HTTP_400_BAD_REQUEST)
        self.assertIn("institution", rejected_cert.data)

    def test_legacy_columns_still_count_toward_completeness(self):
        user = make_user("legacy-score@example.com")
        user.qualification_school = "Legacy School"
        user.qualification_degree = "B.Sc"
        with_columns = compute_profile_completeness(user)
        user.qualification_school = ""
        user.qualification_degree = ""
        without_columns = compute_profile_completeness(user)
        self.assertGreater(with_columns, without_columns)
