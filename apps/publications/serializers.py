from rest_framework import serializers

from .models import Publication, PublicationCategory, PublicationStatus
from .services import allocate_slug


def person_label(user) -> str:
    if user is None:
        return ""
    name = (user.get_full_name() or "").strip()
    return name or user.email


class PublicationSerializer(serializers.ModelSerializer):
    published_by_name = serializers.SerializerMethodField()
    created_by_name = serializers.SerializerMethodField()
    has_original = serializers.SerializerMethodField()

    class Meta:
        model = Publication
        fields = [
            "id",
            "title",
            "slug",
            "summary",
            "body",
            "category",
            "status",
            "effective_on",
            "published_at",
            "published_by_name",
            "created_by_name",
            "created_at",
            "updated_at",
            "has_original",
            "original_filename",
        ]
        read_only_fields = [
            "id",
            "slug",
            "status",
            "published_at",
            "published_by_name",
            "created_by_name",
            "created_at",
            "updated_at",
            "has_original",
            "original_filename",
        ]

    def get_published_by_name(self, obj) -> str:
        return person_label(obj.published_by)

    def get_created_by_name(self, obj) -> str:
        return person_label(obj.created_by)

    def get_has_original(self, obj) -> bool:
        return bool(obj.original_file)

    def validate_title(self, value: str) -> str:
        title = (value or "").strip()
        if not title:
            raise serializers.ValidationError("Add a title.")
        return title

    def validate_summary(self, value: str) -> str:
        return (value or "").strip()

    def validate_body(self, value: str) -> str:
        return (value or "").replace("\r\n", "\n")

    def validate_category(self, value: str) -> str:
        if value not in PublicationCategory.values:
            raise serializers.ValidationError("Choose a category.")
        return value

    def create(self, validated_data):
        user = self.context["request"].user
        validated_data["slug"] = allocate_slug(validated_data["title"])
        validated_data["status"] = PublicationStatus.DRAFT
        validated_data["created_by"] = user
        validated_data["updated_by"] = user
        return super().create(validated_data)

    def update(self, instance, validated_data):
        validated_data.pop("status", None)
        validated_data.pop("slug", None)
        instance.updated_by = self.context["request"].user
        return super().update(instance, validated_data)


def _upload_form(data):
    """Copy multipart data into a dict so blank dates stay null, not the string 'None'."""
    if hasattr(data, "lists"):
        plain = {}
        for key, values in data.lists():
            plain[key] = values[0] if len(values) == 1 else values
    else:
        plain = dict(data)
    for key in ("title", "summary", "category", "effective_on"):
        if plain.get(key, None) in ("", None):
            plain.pop(key, None)
    return plain


class PublicationUploadSerializer(serializers.Serializer):
    """Multipart fields for POST /api/v1/publications/upload/."""

    title = serializers.CharField(
        required=False, allow_blank=True, max_length=200, default=""
    )
    summary = serializers.CharField(
        required=False, allow_blank=True, max_length=400, default=""
    )
    category = serializers.ChoiceField(
        choices=PublicationCategory.choices,
        required=False,
        default=PublicationCategory.POLICY,
    )
    effective_on = serializers.DateField(required=False, allow_null=True, default=None)
    file = serializers.FileField(
        error_messages={
            "required": "Choose a file to upload.",
            "empty": "Choose a file to upload.",
        }
    )

    def to_internal_value(self, data):
        return super().to_internal_value(_upload_form(data))

    def validate_title(self, value: str) -> str:
        return (value or "").strip()

    def validate_summary(self, value: str) -> str:
        return (value or "").strip()
