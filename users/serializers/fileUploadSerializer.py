from rest_framework import serializers
from users.models import FileUpload, Company
from users.serializers.companySerializer import CompanyNoteSerializer, CompanyAttachmentSerializer


class FileUploadSerializer(serializers.ModelSerializer):
    company_count = serializers.SerializerMethodField()
    class Meta:
        model = FileUpload
        fields = ["id", "file", "uploaded_at", "user", "company_count", "pipeline_created"]
        read_only_fields = ["id", "uploaded_at", "user", "company_count", "pipeline_created"]
    def get_company_count(self, obj):  # must be defined
            return obj.companies.count()



# class CompanyPreviewSerializer(serializers.ModelSerializer):
#     # map to your related_name values:
#     notes = CompanyNoteSerializer(source="company_notes", many=True, read_only=True)
#     attachments = CompanyAttachmentSerializer(source="company_attachments", many=True, read_only=True)
#
#     class Meta:
#         model = Company
#         fields = [
#             # core company fields (adjust if you need fewer/more)
#             "id", "file", "user",
#             "company_name", "website", "industry", "revenue", "employees",
#             "hq_location", "contact_person", "email", "phone",
#             "is_validated", "notes", "attachment_link",
#             # nested
#             "notes", "attachments",
#         ]
