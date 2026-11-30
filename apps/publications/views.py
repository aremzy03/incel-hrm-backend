from django.db.models import F
from django.http import Http404
from rest_framework import permissions, status, viewsets
from rest_framework.decorators import action
from rest_framework.parsers import FormParser, MultiPartParser
from rest_framework.response import Response

from apps.accounts.models import RoleName
from apps.accounts.permissions import IsHR

from .models import Publication, PublicationStatus
from .serializers import PublicationSerializer, PublicationUploadSerializer
from .services import (
    archive_publication,
    create_publication_from_upload,
    publish_publication,
)
from .storage import (
    DISPOSITION_ATTACHMENT,
    DISPOSITION_INLINE,
    PRESIGN_EXPIRES_SECONDS,
    presign_publication_original_url,
    stream_publication_original,
)


def _can_manage(user) -> bool:
    return bool(
        user
        and user.is_authenticated
        and (user.has_role(RoleName.HR) or user.is_staff)
    )


class PublicationViewSet(viewsets.ModelViewSet):
    """
    GET    /api/v1/publications/           — published for staff; all for HR
    POST   /api/v1/publications/           — HR (creates a draft)
    POST   /api/v1/publications/upload/    — HR (draft from a PDF)
    GET    /api/v1/publications/:id/
    PATCH  /api/v1/publications/:id/       — HR (status stays put; the original file stays put)
    GET    /api/v1/publications/:id/original/
    POST   /api/v1/publications/:id/publish/
    POST   /api/v1/publications/:id/archive/
    """

    serializer_class = PublicationSerializer
    http_method_names = ["get", "post", "patch", "head", "options"]
    pagination_class = None

    def get_queryset(self):
        qs = Publication.objects.select_related(
            "published_by", "created_by", "updated_by"
        ).order_by(F("published_at").desc(nulls_last=True), "-updated_at")
        if not _can_manage(self.request.user):
            return qs.filter(status=PublicationStatus.PUBLISHED)
        status_filter = self.request.query_params.get("status")
        if status_filter in PublicationStatus.values:
            qs = qs.filter(status=status_filter)
        return qs

    def get_permissions(self):
        if self.action in ("list", "retrieve", "original"):
            return [permissions.IsAuthenticated()]
        return [permissions.IsAuthenticated(), (IsHR | permissions.IsAdminUser)()]

    @action(
        detail=False,
        methods=["post"],
        url_path="upload",
        parser_classes=[MultiPartParser, FormParser],
    )
    def upload(self, request):
        incoming = PublicationUploadSerializer(data=request.data)
        incoming.is_valid(raise_exception=True)
        publication = create_publication_from_upload(request.user, incoming.validated_data)
        return Response(
            self.get_serializer(publication).data,
            status=status.HTTP_201_CREATED,
        )

    @action(detail=True, methods=["get"], url_path="original")
    def original(self, request, pk=None):
        publication = self.get_object()
        if not publication.original_file:
            raise Http404
        content_type = publication.original_content_type or "application/octet-stream"
        filename = publication.original_filename or ""
        storage = publication.original_file.storage
        # The reader asks for the bytes. A presigned URL can expire mid-read
        # and the browser cannot fetch S3 without bucket CORS.
        force_stream = request.query_params.get("stream") == "1"
        disposition = DISPOSITION_INLINE if force_stream else DISPOSITION_ATTACHMENT
        if getattr(storage, "uses_s3", False) and not force_stream:
            url = presign_publication_original_url(
                publication.original_file.name,
                disposition=disposition,
                content_type=content_type,
                filename=filename,
                storage=storage,
            )
            return Response({"url": url, "expires_in": PRESIGN_EXPIRES_SECONDS})
        return stream_publication_original(
            publication.original_file.name,
            disposition=disposition,
            content_type=content_type,
            filename=filename,
            storage=storage,
        )

    @action(detail=True, methods=["post"], url_path="publish")
    def publish(self, request, pk=None):
        publication = publish_publication(self.get_object(), request.user)
        return Response(self.get_serializer(publication).data)

    @action(detail=True, methods=["post"], url_path="archive")
    def archive(self, request, pk=None):
        publication = archive_publication(self.get_object(), request.user)
        return Response(self.get_serializer(publication).data)
