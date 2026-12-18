"""Read and write serializers for qualifications, certifications, and personnel files."""

from rest_framework import serializers

from .models import Certification, PersonnelDocument, Qualification
from .serializers import _UserMinimalSerializer


class _RequiredTextSerializer(serializers.ModelSerializer):
    """Reject a blank required label on create and on the next save of a migrated row."""

    required_field_name = ""
    required_field_message = ""

    def validate(self, attrs):
        instance = getattr(self, "instance", None)
        if self.required_field_name in attrs:
            value = attrs[self.required_field_name]
        elif instance is not None:
            value = getattr(instance, self.required_field_name, "")
        else:
            value = ""
        if not (value or "").strip():
            raise serializers.ValidationError(
                {self.required_field_name: self.required_field_message}
            )
        if self.required_field_name in attrs:
            attrs[self.required_field_name] = value.strip()
        return attrs


def _file_metadata(obj):
    if not obj.file:
        return None
    uploaded_by = None
    if obj.uploaded_by_id:
        uploaded_by = _UserMinimalSerializer(obj.uploaded_by).data
    return {
        "original_filename": obj.original_filename,
        "content_type": obj.content_type,
        "size": obj.size,
        "uploaded_by": uploaded_by,
    }


class QualificationWriteSerializer(_RequiredTextSerializer):
    required_field_name = "school"
    required_field_message = "School is required."

    class Meta:
        model = Qualification
        fields = ("school", "course", "degree", "grade", "start_date", "end_date")
        extra_kwargs = {
            "school": {
                "required": True,
                "allow_blank": False,
                "error_messages": {
                    "required": "School is required.",
                    "blank": "School is required.",
                },
            },
            "course": {"required": False, "allow_blank": True},
            "degree": {"required": False, "allow_blank": True},
            "grade": {"required": False, "allow_blank": True},
            "start_date": {"required": False, "allow_null": True},
            "end_date": {"required": False, "allow_null": True},
        }


class QualificationSerializer(serializers.ModelSerializer):
    """Qualification row. ``file`` is null until a file is attached. No stored URL."""

    file = serializers.SerializerMethodField()

    class Meta:
        model = Qualification
        fields = (
            "id",
            "school",
            "course",
            "degree",
            "grade",
            "start_date",
            "end_date",
            "file",
            "created_at",
            "updated_at",
        )
        read_only_fields = fields

    def get_file(self, obj):
        return _file_metadata(obj)


class CertificationWriteSerializer(_RequiredTextSerializer):
    required_field_name = "institution"
    required_field_message = "Institution is required."

    class Meta:
        model = Certification
        fields = (
            "institution",
            "course",
            "issuing_body",
            "license_number",
            "start_date",
            "end_date",
        )
        extra_kwargs = {
            "institution": {
                "required": True,
                "allow_blank": False,
                "error_messages": {
                    "required": "Institution is required.",
                    "blank": "Institution is required.",
                },
            },
            "course": {"required": False, "allow_blank": True},
            "issuing_body": {"required": False, "allow_blank": True},
            "license_number": {"required": False, "allow_blank": True},
            "start_date": {"required": False, "allow_null": True},
            "end_date": {"required": False, "allow_null": True},
        }


class CertificationSerializer(serializers.ModelSerializer):
    """Certification row. ``file`` is null until a file is attached. No stored URL."""

    file = serializers.SerializerMethodField()

    class Meta:
        model = Certification
        fields = (
            "id",
            "institution",
            "course",
            "issuing_body",
            "license_number",
            "start_date",
            "end_date",
            "file",
            "created_at",
            "updated_at",
        )
        read_only_fields = fields

    def get_file(self, obj):
        return _file_metadata(obj)


class PersonnelDocumentSerializer(serializers.ModelSerializer):
    """Profile document metadata. Bytes are opened through the link action."""

    uploaded_by = _UserMinimalSerializer(read_only=True)

    class Meta:
        model = PersonnelDocument
        fields = (
            "id",
            "category",
            "original_filename",
            "content_type",
            "size",
            "uploaded_by",
            "created_at",
        )
        read_only_fields = fields
