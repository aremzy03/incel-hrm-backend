"""Staff profile document, qualification, and certification APIs."""

from django.contrib.auth import get_user_model
from django.http import FileResponse, Http404
from django.shortcuts import get_object_or_404
from rest_framework import permissions, status
from rest_framework.exceptions import ValidationError
from rest_framework.response import Response
from rest_framework.views import APIView

from .document_serializers import (
    CertificationSerializer,
    CertificationWriteSerializer,
    PersonnelDocumentSerializer,
    QualificationSerializer,
    QualificationWriteSerializer,
)
from .models import Certification, PersonnelDocument, PersonnelDocumentCategory, Qualification
from .permissions import CanAccessPersonnelRecords
from .personnel_files import (
    attach_row_file,
    clear_row_file,
    create_certification,
    create_qualification,
    delete_row,
    parse_document_category,
    save_personnel_document,
    save_row_fields,
)
from .storage import (
    DISPOSITION_ATTACHMENT,
    DISPOSITION_INLINE,
    PRESIGN_EXPIRES_SECONDS,
    presign_personnel_document_url,
    stream_personnel_document,
)

User = get_user_model()


def parse_disposition(data):
    raw = data.get("disposition") if hasattr(data, "get") else ""
    disposition = str(raw or "").strip().lower()
    if disposition not in (DISPOSITION_INLINE, DISPOSITION_ATTACHMENT):
        raise ValidationError(
            {"disposition": "disposition must be 'inline' or 'attachment'."}
        )
    return disposition


def personnel_file_link_response(file_field, *, disposition, content_type, filename):
    """Presign for 300 seconds on S3, or stream the local file. Never store the URL."""
    if not getattr(file_field, "name", ""):
        raise Http404
    storage = file_field.storage
    if getattr(storage, "uses_s3", False):
        url = presign_personnel_document_url(
            file_field.name,
            disposition=disposition,
            content_type=content_type,
            filename=filename,
            expires_in=PRESIGN_EXPIRES_SECONDS,
            storage=storage,
        )
        return Response({"url": url, "expires_in": PRESIGN_EXPIRES_SECONDS})
    return stream_personnel_document(
        file_field.name,
        disposition=disposition,
        content_type=content_type,
        filename=filename,
        storage=storage,
    )


class _EmployeeAPIView(APIView):
    permission_classes = [permissions.IsAuthenticated, CanAccessPersonnelRecords]
    personnel_access = "read"

    def employee(self):
        return get_object_or_404(User, pk=self.kwargs["user_id"])


class _RowListCreateView(_EmployeeAPIView):
    """GET list and POST create. ``personnel_access`` makes POST a write."""

    personnel_access = "list_or_create"
    model = None
    read_serializer = None
    write_serializer = None
    create_row = None

    def get(self, request, user_id):
        employee = self.employee()
        rows = self.model.objects.filter(employee=employee).select_related("uploaded_by")
        return Response(self.read_serializer(rows, many=True).data)

    def post(self, request, user_id):
        employee = self.employee()
        serializer = self.write_serializer(data=request.data)
        serializer.is_valid(raise_exception=True)
        row = self.create_row(employee, serializer.validated_data)
        return Response(self.read_serializer(row).data, status=status.HTTP_201_CREATED)


class _RowDetailView(_EmployeeAPIView):
    personnel_access = "write"
    model = None
    row_kwarg = ""
    read_serializer = None
    write_serializer = None
    refresh_completeness = False

    def get_row(self):
        return get_object_or_404(
            self.model.objects.select_related("uploaded_by", "employee"),
            pk=self.kwargs[self.row_kwarg],
            employee_id=self.kwargs["user_id"],
        )

    def patch(self, request, user_id, **kwargs):
        row = self.get_row()
        serializer = self.write_serializer(row, data=request.data, partial=True)
        serializer.is_valid(raise_exception=True)
        save_row_fields(
            row,
            serializer.validated_data,
            refresh_completeness=self.refresh_completeness,
        )
        row.refresh_from_db()
        return Response(self.read_serializer(row).data)

    def delete(self, request, user_id, **kwargs):
        row = self.get_row()
        delete_row(row, refresh_completeness=self.refresh_completeness)
        return Response(status=status.HTTP_204_NO_CONTENT)


class _RowFileView(_EmployeeAPIView):
    personnel_access = "write"
    model = None
    row_kwarg = ""
    read_serializer = None

    def get_row(self):
        return get_object_or_404(
            self.model.objects.select_related("uploaded_by"),
            pk=self.kwargs[self.row_kwarg],
            employee_id=self.kwargs["user_id"],
        )

    def post(self, request, user_id, **kwargs):
        row = self.get_row()
        created = attach_row_file(row, request.FILES.get("file"), request.user)
        row = self.get_row()
        code = status.HTTP_201_CREATED if created else status.HTTP_200_OK
        return Response(self.read_serializer(row).data, status=code)

    def delete(self, request, user_id, **kwargs):
        row = self.get_row()
        if not clear_row_file(row):
            raise Http404
        return Response(status=status.HTTP_204_NO_CONTENT)


class _RowFileLinkView(_EmployeeAPIView):
    personnel_access = "read"
    model = None
    row_kwarg = ""

    def post(self, request, user_id, **kwargs):
        row = get_object_or_404(
            self.model,
            pk=self.kwargs[self.row_kwarg],
            employee_id=self.kwargs["user_id"],
        )
        disposition = parse_disposition(request.data)
        return personnel_file_link_response(
            row.file,
            disposition=disposition,
            content_type=row.content_type,
            filename=row.original_filename,
        )


class QualificationListCreateView(_RowListCreateView):
    model = Qualification
    read_serializer = QualificationSerializer
    write_serializer = QualificationWriteSerializer
    create_row = staticmethod(create_qualification)


class QualificationDetailView(_RowDetailView):
    model = Qualification
    row_kwarg = "qualification_id"
    read_serializer = QualificationSerializer
    write_serializer = QualificationWriteSerializer
    refresh_completeness = True


class QualificationFileView(_RowFileView):
    model = Qualification
    row_kwarg = "qualification_id"
    read_serializer = QualificationSerializer


class QualificationFileLinkView(_RowFileLinkView):
    model = Qualification
    row_kwarg = "qualification_id"


class CertificationListCreateView(_RowListCreateView):
    model = Certification
    read_serializer = CertificationSerializer
    write_serializer = CertificationWriteSerializer
    create_row = staticmethod(create_certification)


class CertificationDetailView(_RowDetailView):
    model = Certification
    row_kwarg = "certification_id"
    read_serializer = CertificationSerializer
    write_serializer = CertificationWriteSerializer


class CertificationFileView(_RowFileView):
    model = Certification
    row_kwarg = "certification_id"
    read_serializer = CertificationSerializer


class CertificationFileLinkView(_RowFileLinkView):
    model = Certification
    row_kwarg = "certification_id"


class PersonnelDocumentListCreateView(_EmployeeAPIView):
    """
    GET/POST /api/v1/users/{user_id}/documents/

    POST is multipart with ``file`` and ``category``
    (PASSPORT, NYSC, PROOF_OF_ADDRESS, or NEXT_OF_KIN).
    NYSC and next of kin add a file. Passport and proof of address replace
    the previous file.
    """

    personnel_access = "list_or_create"

    def get(self, request, user_id):
        employee = self.employee()
        rows = PersonnelDocument.objects.filter(employee=employee).select_related("uploaded_by")
        raw_category = request.query_params.get("category")
        if raw_category is not None and str(raw_category).strip():
            rows = rows.filter(category=parse_document_category(raw_category))
        return Response(PersonnelDocumentSerializer(rows, many=True).data)

    def post(self, request, user_id):
        employee = self.employee()
        category = parse_document_category(request.data.get("category"))
        document = save_personnel_document(
            employee,
            request.FILES.get("file"),
            category,
            request.user,
        )
        return Response(
            PersonnelDocumentSerializer(document).data,
            status=status.HTTP_201_CREATED,
        )


class PersonnelDocumentDetailView(_EmployeeAPIView):
    personnel_access = "write"

    def delete(self, request, user_id, document_id):
        document = get_object_or_404(
            PersonnelDocument,
            pk=document_id,
            employee_id=user_id,
        )
        document.delete()
        return Response(status=status.HTTP_204_NO_CONTENT)


class PersonnelDocumentLinkView(_EmployeeAPIView):
    personnel_access = "read"

    def post(self, request, user_id, document_id):
        document = get_object_or_404(
            PersonnelDocument,
            pk=document_id,
            employee_id=user_id,
        )
        disposition = parse_disposition(request.data)
        return personnel_file_link_response(
            document.file,
            disposition=disposition,
            content_type=document.content_type,
            filename=document.original_filename,
        )


class PersonnelPassportView(APIView):
    """
    GET /api/v1/users/{user_id}/passport/

    Any signed-in user can load this image. It is the profile photo.
    Upload, replace, and delete stay on the documents API.
    """

    permission_classes = [permissions.IsAuthenticated]

    def get(self, request, user_id):
        get_object_or_404(User, pk=user_id)
        document = (
            PersonnelDocument.objects.filter(
                employee_id=user_id,
                category=PersonnelDocumentCategory.PASSPORT,
            )
            .order_by("-created_at", "-id")
            .first()
        )
        if document is None or not getattr(document.file, "name", ""):
            raise Http404
        storage = document.file.storage
        if getattr(storage, "uses_s3", False):
            opened = storage.open(document.file.name, "rb")
            response = FileResponse(
                opened,
                content_type=document.content_type or "image/jpeg",
            )
        else:
            response = stream_personnel_document(
                document.file.name,
                disposition=DISPOSITION_INLINE,
                content_type=document.content_type,
                filename=document.original_filename,
                storage=storage,
            )
        response["Cache-Control"] = "private, no-store"
        return response
