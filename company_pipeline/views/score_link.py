# company_pipeline/views/score_links.py
from __future__ import annotations

from urllib.parse import urlencode

from django.conf import settings
from django.shortcuts import redirect, get_object_or_404

from rest_framework.views import APIView
from rest_framework import permissions

from company_pipeline.models.scoring import CompanyScoreLink


class CompanyScoreTrackRedirectView(APIView):
    """
    GET /api/score/track/<token>/

    - Marks the score link as clicked (analytics).
    - Redirects to frontend with `target_name` and `file_url` in query params.
    """
    permission_classes = [permissions.AllowAny]

    def get(self, request, token: str):
        link = get_object_or_404(
            CompanyScoreLink.objects.select_related("company"),
            token=token,
        )

        # 1) Analytics
        try:
            link.mark_clicked()
        except Exception:
            pass

        company = link.company
        target_name = getattr(company, "target_name", "") or getattr(company, "name", "") or str(company)
        file_url = link.file_url or ""

        # 2) Frontend URL
        base_frontend = getattr(
            settings,
            "SCORECARD_FRONTEND_URL",
            "https://introact.netlify.app/scorecard",
        )

        qs = urlencode(
            {
                "target_name": target_name,
                "file_url": file_url,
            }
        )
        dest = f"{base_frontend.rstrip('/')}?{qs}"

        return redirect(dest)
