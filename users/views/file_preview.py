from __future__ import annotations

from rest_framework import generics, status
from rest_framework.response import Response
from rest_framework.parsers import JSONParser, MultiPartParser, FormParser

from ..permissions import IsAnalystOrSuperuser
from users.utils.file_parser import DataPreviewer


class ParseCompaniesPreviewView(generics.GenericAPIView):
    """
    POST multipart/form-data
    {
      file: companies.xlsx | companies.csv
    }

    → Returns a preview payload (rows, missing_data_rows, duplicates, issues)
      using the actual spreadsheet headers, e.g.
      ["Sr.", "Target Name", "Lead Date", "Bucket", "Finder", "Website",
       "Contact Designation", "Sector", "Name", "Phone Number", "Email",
       "Industry", "Region/Country", "Business Overview", "Latest Available Revenue ($)",
       "Revenue Growth (%)", "EBITDA ($)", "EBITDA Margin (%)",
       "Latest PMV ($M)", "SPAC Readiness", "PartnerCap Readiness",
       "Intro-act Readiness", "Sources/References", "Comment"]
    """
    permission_classes = [IsAnalystOrSuperuser]
    parser_classes = [MultiPartParser, FormParser]

    def post(self, request, *args, **kwargs):
        uploaded_file = request.data.get("file")
        if not uploaded_file:
            return Response(
                {"error": "No file was uploaded (field 'file' missing)."},
                status=status.HTTP_400_BAD_REQUEST,
            )
        try:
            previewer = DataPreviewer(max_rows=5_000)
            # Only one sheet expected — parse directly
            payload = previewer.build_payload(uploaded_file)

            if payload.get("message"):
                # message present means invalid or empty file
                return Response(payload, status=status.HTTP_400_BAD_REQUEST)
            return Response(payload, status=status.HTTP_200_OK)
        except ValueError as ve:
            return Response({"error": str(ve)}, status=status.HTTP_400_BAD_REQUEST)
        except Exception as exc:
            return Response({"error": f"Could not parse file: {exc}"}, status=status.HTTP_400_BAD_REQUEST)


class RevalidateCompaniesView(generics.GenericAPIView):
    """
    POST application/json
    {
      "rows": [
        { "Target Name": "...", "Email": "...", ... },
        ...
      ]
    }

    → Revalidates JSON data from the client using the same logic as preview.
    """
    permission_classes = [IsAnalystOrSuperuser]
    parser_classes = [JSONParser]

    def post(self, request, *args, **kwargs):
        body = request.data
        rows = body.get("rows") if isinstance(body, dict) else body

        if rows is None or not isinstance(rows, list):
            return Response(
                {"error": "Provide JSON with 'rows': [...] or a JSON array of row objects."},
                status=status.HTTP_400_BAD_REQUEST,
            )
        try:
            previewer = DataPreviewer(max_rows=5_000)
            payload = previewer.build_payload_from_rows(rows)
            return Response(payload, status=status.HTTP_200_OK)
        except Exception as exc:
            return Response({"error": f"Could not revalidate data: {exc}"}, status=status.HTTP_400_BAD_REQUEST)
