from __future__ import annotations

from django.db import transaction
from django.db.models import Count, Prefetch
from django.db.models.deletion import ProtectedError

from rest_framework import generics, status
from rest_framework.parsers import JSONParser
from rest_framework.response import Response

from users.models.userFile import FileUpload
from users.models.company import Company, CompanyAttachment, CompanyNote
from users.serializers.fileUploadSerializer import FileUploadSerializer
from users.serializers.companySerializer import (
    CompanySerializer,
    CompanyPreviewSerializer,        # keep available (not used below)
    CompanyOriginalIOSerializer,     # <- outputs EXACT spreadsheet headers
)
from users.permissions import IsAnalystOrSuperuser

# NEW: use the updated flexible ingestor & parser
from users.utils.file_upload import CompanyIngestor
from users.utils.file_parser import parse_file


class FileUploadView(generics.CreateAPIView):
    """
    POST application/json
    {
      "filename": "companies.xlsx" | "companies.csv",
      "rows": [ { "Sr.": ..., "Target Name": ..., ... }, ... ]  // EXACT headers
    }
    Creates the file (CSV/XLSX) and uploads it, then bulk-creates Company rows.
    """
    serializer_class = FileUploadSerializer
    permission_classes = [IsAnalystOrSuperuser]
    parser_classes = [JSONParser]

    def create(self, request, *args, **kwargs):
        body = request.data or {}
        filename = body.get("filename")
        rows = body.get("rows")
        merge_rows = body.get("merge")

        if not isinstance(filename, str) or not filename.strip():
            return Response(
                {"error": "Provide 'filename' with extension (.csv or .xlsx)."},
                status=status.HTTP_400_BAD_REQUEST,
            )
        if not isinstance(rows, list) or not rows:
            return Response(
                {"error": "Provide non-empty 'rows': [...] array."},
                status=status.HTTP_400_BAD_REQUEST,
            )

        ingestor = CompanyIngestor()
        ingestor.set_merge_index(merge_rows)
        file_instance = None

        try:
            content = ingestor.build_content_file(filename, rows)
            batch_size = ingestor.optimal_batch_size()

            with transaction.atomic():
                serializer = self.get_serializer(data={"file": content})
                serializer.is_valid(raise_exception=True)
                file_instance = serializer.save(user=request.user)

                created = ingestor.bulk_insert_companies(
                    rows, file_instance, request.user, batch_size=batch_size
                )

            return Response(
                {
                    "file": FileUploadSerializer(file_instance).data,
                    "created_companies": created,
                    "batch_size": batch_size,
                    "message": f"Created {created} companies and uploaded '{file_instance.file.name}'.",
                },
                status=status.HTTP_201_CREATED,
            )

        except Exception as exc:
            if file_instance and getattr(file_instance, "file", None):
                try:
                    file_instance.file.delete(save=False)
                except Exception:
                    pass
            return Response({"error": f"Failed to ingest JSON: {exc}"}, status=status.HTTP_400_BAD_REQUEST)


class FileListView(generics.ListAPIView):
    serializer_class = FileUploadSerializer
    permission_classes = [IsAnalystOrSuperuser]

    def get_queryset(self):
        # Base queryset for the current user
        qs = FileUpload.objects.filter(user=self.request.user)

        # Optional filename filter (e.g. /api/uploads/?file_name=report)
        file_name = self.request.query_params.get("q")
        if file_name:
            qs = qs.filter(file__icontains=file_name)

        # Add company count and order by most recent upload
        return qs.annotate(company_count=Count("companies")).order_by("-uploaded_at")

class DeleteFileView(generics.GenericAPIView):
    serializer_class = FileUploadSerializer
    permission_classes = [IsAnalystOrSuperuser]

    def delete(self, request, *args, **kwargs):
        file_id = request.query_params.get("id")  # read from URL params
        if not file_id:
            return Response(
                {"error": "File id is required in query params."},
                status=status.HTTP_400_BAD_REQUEST,
            )

        try:
            file = (
                FileUpload.objects.filter(user=request.user)
                .annotate(company_count=Count("companies"))
                .get(id=file_id)
            )
        except FileUpload.DoesNotExist:
            return Response(
                {"error": "File not found or not authorized."},
                status=status.HTTP_404_NOT_FOUND,
            )
        try:
            file.delete()
        except ProtectedError:
            return Response(
                {
                    "message": "This file is already linked to a pipeline and cannot be deleted at this time."
                },
                status=status.HTTP_400_BAD_REQUEST,
            )
        return Response({"message": "deleted successfully."}, status=status.HTTP_200_OK)


class FilePreviewView(generics.RetrieveAPIView):
    """
    Returns a preview of the companies for a file.
    We return rows using the EXACT spreadsheet headers via CompanyOriginalIOSerializer.
    """
    serializer_class = FileUploadSerializer
    queryset = FileUpload.objects.all()
    permission_classes = [IsAnalystOrSuperuser]

    def retrieve(self, request, *args, **kwargs):
        instance = self.get_object()

        companies_qs = (
            Company.objects.filter(file=instance)
            # DO NOT use .only() here because we expose many fields & exact-header mapping;
            # .only() risks missing fields that the serializer reads.
            .select_related("file", "user")
            .annotate(
                notes_count=Count("company_notes", distinct=True),
                attachments_count=Count("company_attachments", distinct=True),
            )
            .prefetch_related(
                Prefetch(
                    "company_notes",
                    queryset=CompanyNote.objects.only("id", "company_id", "body", "created_at").order_by("-created_at"),
                    to_attr="_prefetch_all_notes",
                ),
                Prefetch(
                    "company_attachments",
                    queryset=CompanyAttachment.objects.only("id", "company_id", "title", "file", "created_at").order_by("-created_at"),
                    to_attr="_prefetch_all_attachments",
                ),
            )
            .order_by("target_name")
        )

        return Response(
            {
                "file": FileUploadSerializer(instance).data,
                "preview": CompanyOriginalIOSerializer(companies_qs, many=True).data,
            }
        )


class ExtractCompanyDataView(generics.GenericAPIView):
    """
    Parse the already-uploaded file on disk and create Company rows (EXACT headers).
    - Auto-selects the "Preliminary" sheet when present; otherwise the only/first sheet.
    - Optional query param: ?header_row=<0-based index> (e.g., Excel row 7 -> header_row=6)
    """
    serializer_class = CompanySerializer
    permission_classes = [IsAnalystOrSuperuser]
    parser_classes = [JSONParser]

    def post(self, request, pk):
        try:
            file_instance = FileUpload.objects.get(pk=pk, user=request.user)
        except FileUpload.DoesNotExist:
            return Response({"error": "File not found"}, status=404)

        header_row = request.query_params.get("header_row")
        header_row = int(header_row) if (header_row not in (None, "",)) else None

        file_path = file_instance.file.path
        try:
            # parse_file keeps the ORIGINAL headers intact and auto-picks the sheet.
            rows = parse_file(file_path, sheet_name=None, header_row=header_row)
        except Exception as exc:
            return Response({"error": f"Could not parse file: {exc}"}, status=400)

        ingestor = CompanyIngestor()
        batch_size = ingestor.optimal_batch_size()

        with transaction.atomic():
            created = ingestor.bulk_insert_companies(
                rows, file_instance, request.user, batch_size=batch_size
            )

        return Response({"created_companies": created}, status=201)
