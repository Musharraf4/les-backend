# company_pipeline/views/performance.py
from __future__ import annotations

from datetime import date, timedelta

from django.db.models import Count, Q
from django.db.models.functions import TruncDate
from django.utils import timezone

from rest_framework.views import APIView
from rest_framework.response import Response
from rest_framework.permissions import IsAuthenticated

from company_pipeline.models.ai_calling import AiCallSession
from company_pipeline.models.scoring import CompanyCallScore
from company_pipeline.models import PipelineItem
from users.models.company import Company


# -----------------------------
# CONFIGURATION
# -----------------------------

# Current-stage that means “shortlisted”
HUMAN_REVIEW_STAGE_CODE = "human_review"

# Minimum calls to consider sector ranking valid
MIN_CALLS_PER_SECTOR = 5


# -----------------------------
# DATE RANGE HELPER
# -----------------------------
def _compute_date_range(range_key: str, today: date):
    if range_key == "last_week":
        end = today
        start = end - timedelta(days=7)
    elif range_key == "this_month":
        start = today.replace(day=1)
        end = today
    elif range_key == "last_month":
        first_this_month = today.replace(day=1)
        end = first_this_month - timedelta(days=1)
        start = end.replace(day=1)
    elif range_key == "this_quarter":
        quarter = (today.month - 1) // 3 + 1
        first_month = 3 * (quarter - 1) + 1
        start = date(today.year, first_month, 1)
        end = today
    elif range_key == "this_year":
        start = date(today.year, 1, 1)
        end = today
    else:
        end = today
        start = end - timedelta(days=30)
    return start, end


# ================================================================
# MAIN API
# ================================================================
class GlobalReportsCallStats(APIView):
    """
    GET /company/dashboard/performance/?range=this_month

    Shortlisted = pipeline_item.current_stage.template.code == "human_review"
    Quality Score = calls with weighted_sum >= 20
    Call Conversion = (calls happened) ÷ (emails sent) × 100
    """

    permission_classes = [IsAuthenticated]

    def get(self, request):
        range_key = request.query_params.get("range_code", "this_month")
        today = timezone.now().date()
        start_date, end_date = _compute_date_range(range_key, today)

        # ------------------------------------------------------------
        # BASE CALL QUERY: Completed call sessions in date range
        # ------------------------------------------------------------
        sessions = (
            AiCallSession.objects
            .filter(
                status="ended",
                ended_at__date__gte=start_date,
                ended_at__date__lte=end_date,
            )
            .select_related(
                "pipeline_item__company",
                "pipeline_item__current_stage__template",
            )
        )

        shortlisted_q = Q(
            pipeline_item__current_stage__template__code=HUMAN_REVIEW_STAGE_CODE
        )

        # ============================================================
        # 1. MONTHLY PERFORMANCE TREND
        # ============================================================
        daily_stats = (
            sessions
            .annotate(day=TruncDate("ended_at"))
            .values("day")
            .annotate(
                total_calls=Count("id"),
                shortlisted_calls=Count("id", filter=shortlisted_q),
            )
            .order_by("day")
        )

        trend_points = []
        for row in daily_stats:
            total = row["total_calls"]
            shortlisted = row["shortlisted_calls"]
            rate = (shortlisted / total * 100.0) if total else 0.0

            trend_points.append({
                "date": row["day"].isoformat(),
                "conversion_rate": round(rate, 1)
            })

        trend = {
            "granularity": "day",
            "points": trend_points,
        }

        # ============================================================
        # 2. TOP PERFORMING SECTOR  (unchanged logic)
        # ============================================================
        sector_rows = (
            sessions
            .exclude(pipeline_item__company__sector__isnull=True)
            .exclude(pipeline_item__company__sector__exact="")
            .values("pipeline_item__company__sector")
            .annotate(
                total_calls=Count("id"),
                shortlisted_calls=Count("id", filter=shortlisted_q),
            )
        )

        sector_rows = list(sector_rows)
        total_shortlisted_across_sectors = sum(
            r["shortlisted_calls"] for r in sector_rows
        )

        best_sector_obj = None
        best_rate = 0.0

        for r in sector_rows:
            total = r["total_calls"]
            shortlisted = r["shortlisted_calls"]

            rate = (shortlisted / total * 100.0) if total else 0.0
            if rate > best_rate:
                best_rate = rate
                best_sector_obj = r

        if best_sector_obj:
            top_sector = {
                "sector": best_sector_obj["pipeline_item__company__sector"],
                "conversion_rate": round(best_rate, 1),
                "share_of_shortlisted": round(
                    (best_sector_obj["shortlisted_calls"] /
                     total_shortlisted_across_sectors * 100.0)
                    if total_shortlisted_across_sectors else 0.0, 1
                ),
                "total_calls": best_sector_obj["total_calls"],
                "shortlisted_calls": best_sector_obj["shortlisted_calls"],
            }
        else:
            top_sector = None

        # ============================================================
        # 3. QUALITY SCORE  (UPDATED)
        # ============================================================
        # Calls that have an AI score in the date range
        score_qs = (
            CompanyCallScore.objects
            .filter(
                created_at__date__gte=start_date,
                created_at__date__lte=end_date,
            )
        )

        total_scored = score_qs.count()
        passed = score_qs.filter(weighted_sum__gte=10).count()

        quality_pct = (passed / total_scored * 100.0) if total_scored else 0.0

        quality_score = {
            "quality_pct": round(quality_pct, 1),
            "total_scored_calls": total_scored,
            "calls_with_score_above_20": passed,
        }

        # ============================================================
        # 4. CALL CONVERSION = Email → Call ratio
        # ============================================================
        # Emails sent = pipeline items where emailed_at is not null
        emailed_items = PipelineItem.objects.filter(
            emailed_at__date__gte=start_date,
            emailed_at__date__lte=end_date,
        )

        email_count = emailed_items.count()

        call_count = sessions.count()

        call_conversion_pct = (
            call_count / email_count * 100.0
            if email_count else 0.0
        )

        call_conversion = {
            "conversion_pct": round(call_conversion_pct, 1),
            "emails_sent": email_count,
            "calls_happened": call_count,
        }

        # ============================================================
        # FINAL RESPONSE
        # ============================================================
        return Response({
            "range": range_key,
            "trend": trend,
            "kpis": {
                "top_sector": top_sector,
                "quality_score": quality_score,
                "call_conversion": call_conversion,
            },
        })
