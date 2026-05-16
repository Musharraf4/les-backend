from rest_framework import serializers

from users.constants.company_headers import FIELD_MAP, ORIGINAL_HEADERS
from users.models.company import Company, CompanyAttachment, CompanyNote, EmailTemplate


class CompanySerializer(serializers.ModelSerializer):
    class Meta:
        model = Company
        fields = "__all__"
        read_only_fields = ["id", "user", "file"]


class CompanyNoteSerializer(serializers.ModelSerializer):

    class Meta:
        model = CompanyNote
        fields = ["id", "company", "body", "created_at"]
        read_only_fields = ["id", "created_at"]


class CompanyAttachmentSerializer(serializers.ModelSerializer):

    class Meta:
        model = CompanyAttachment
        fields = ["id", "company", "title", "file", "created_at"]
        read_only_fields = ["id", "created_at"]

    def validate(self, attrs):
        if not attrs.get("file"):
            raise serializers.ValidationError("Provide file.")
        return attrs


class CompanyNotePreviewSerializer(serializers.ModelSerializer):
    class Meta:
        model = CompanyNote
        fields = ["id", "body", "created_at"]

class CompanyAttachmentPreviewSerializer(serializers.ModelSerializer):
    url = serializers.SerializerMethodField()

    class Meta:
        model = CompanyAttachment
        fields = ["id", "title", "file", "created_at", "url"]

    def get_url(self, obj):
        try:
            return obj.file.url if obj.file else None
        except Exception:
            return None

class CompanyPreviewSerializer(serializers.ModelSerializer):
    notes = serializers.SerializerMethodField()
    attachments = serializers.SerializerMethodField()
    notes_count = serializers.IntegerField(read_only=True)
    attachments_count = serializers.IntegerField(read_only=True)

    class Meta:
        model = Company
        fields = [
            "id", "file", "user",
            "target_name", "website", "industry", "revenue", "employees",
            "hq_location", "contact_person", "email", "phone",
            "is_validated",
            "notes_count", "attachments_count",
            "notes", "attachments",
        ]

    def get_notes(self, obj):
        data = getattr(obj, "_prefetch_all_notes", None)
        if data is None:  # safety fallback (still hits prefetch cache if present)
            data = obj.company_notes.all()
        return CompanyNotePreviewSerializer(data, many=True).data

    def get_attachments(self, obj):
        data = getattr(obj, "_prefetch_all_attachments", None)
        if data is None:
            data = obj.company_attachments.all()
        return CompanyAttachmentPreviewSerializer(data, many=True).data

class CompanyOriginalIOSerializer(serializers.ModelSerializer):
    """
    Exposes the EXACT spreadsheet column names in the API.
    - Output keys are the original headers.
    - Input payload can use original headers; we map them back to model fields.
    """
    class Meta:
        model = Company
        fields = "__all__"

    def to_internal_value(self, data):
        """
        Accept payloads using exact headers; convert to model field names.
        """
        if not isinstance(data, dict):
            return super().to_internal_value(data)

        # Rebuild dict with model field keys
        remapped = {}
        for header, field in FIELD_MAP.items():
            if header in data:
                remapped[field] = data[header]
        # pass-through meta if provided
        for meta_key in ("id", "file", "user", "is_validated", "extra_data"):
            if meta_key in data:
                remapped[meta_key] = data[meta_key]

        return super().to_internal_value(remapped)


class EmailTemplateSerializer(serializers.ModelSerializer):
    class Meta:
        model = EmailTemplate
        fields = ["id","name","subject","body", "is_active"]
