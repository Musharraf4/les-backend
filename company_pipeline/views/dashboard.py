# company_pipeline/views/dashboard_global.py
from __future__ import annotations

from collections import defaultdict
from datetime import timedelta, date

from django.db.models import Count, Min, Q
from django.db.models.functions import TruncMonth, TruncDate
from django.utils import timezone

from rest_framework.views import APIView
from rest_framework.response import Response
from rest_framework.permissions import IsAuthenticated

from users.models.company import Company
from users.models.userFile import FileUpload
from company_pipeline.models import PipelineItem, PipelineStage, PipelineTransition
from company_pipeline.models.ai_calling import AiCallSession
from company_pipeline.models.scoring import CompanyCallScore


# Current-stage that means “shortlisted” (for performance stats)
HUMAN_REVIEW_STAGE_CODE = "human_review"
MIN_CALLS_PER_SECTOR = 5  # currently not enforced but kept for future use


class GlobalDashboardStatsView(APIView):
    """
    PLATFORM-WIDE dashboard (no pipeline filter) + performance stats.

    GET /company/dashboard/global/?range_code=this_month

    range_code options:
      - last_week
      - this_month
      - last_month
      - this_quarter
      - this_year  (default)
      - all_time   (no date filtering on KPIs/performance, full history graph)

    Returns:
      {
        "kpis": {...},                # global KPIs (range-based)
        "sector_breakdown": {...},
        "progress": {
          "labels": [...],
          "series": {...},
          "granularity": "day" | "month"
        },
        "recent_activity": [...],
        "performance": {              # merged from GlobalReportsCallStats
          "trend": {...},
          "kpis": {
            "top_sector": {...},
            "quality_score": {...},
            "call_conversion": {...}
          }
        },
        "range": "..."
      }
    """
    permission_classes = [IsAuthenticated]
    CACHE_TTL = 60 * 5  # 5 minutes

    # stage template codes
    SHORTLISTED_CODE = "shortlisted"   # kept for reference if you still use it elsewhere
    MISSED_CODE = "missed"
    AI_ANALYSIS_CODE = "ai_analysis"

    @staticmethod
    def _shift_months(dt, delta):
        y = dt.year + (dt.month - 1 + delta) // 12
        m = (dt.month - 1 + delta) % 12 + 1
        return dt.replace(year=y, month=m)

    @staticmethod
    def _get_range_bounds(range_code: str):
        """
        Returns (start_dt, end_dt, granularity) as timezone-aware datetimes.

        granularity:
          - "day"   → daily buckets
          - "month" → monthly buckets
        """
        now_dt = timezone.now()
        today: date = now_dt.date()

        range_code = (range_code or "").lower()
        if range_code not in {
            "last_week",
            "this_month",
            "last_month",
            "this_quarter",
            "this_year",
            "all_time",
        }:
            range_code = "this_year"

        # Special handling: all_time
        if range_code == "all_time":
            # Earliest PipelineItem.created_at as start (fallback = Jan 1 this year)
            agg = PipelineItem.objects.aggregate(min_created=Min("created_at"))
            min_created = agg["min_created"]
            if min_created is None:
                start_date = date(today.year, 1, 1)
                start_dt = timezone.make_aware(
                    timezone.datetime.combine(start_date, timezone.datetime.min.time())
                )
            else:
                # Ensure aware datetime
                if timezone.is_naive(min_created):
                    min_created = timezone.make_aware(min_created)
                start_dt = min_created

            end_dt = now_dt
            granularity = "month"
            return start_dt, end_dt, granularity

        if range_code == "last_week":
            # Last 7 days including today
            start_date = today - timedelta(days=6)
            end_date = today
            granularity = "day"

        elif range_code == "this_month":
            start_date = today.replace(day=1)
            end_date = today
            granularity = "day"

        elif range_code == "last_month":
            # Previous calendar month
            first_of_this_month = today.replace(day=1)
            last_month_end = first_of_this_month - timedelta(days=1)
            start_date = last_month_end.replace(day=1)
            end_date = last_month_end
            granularity = "day"

        elif range_code == "this_quarter":
            # Quarter based on month 1/4/7/10
            month = today.month
            if month <= 3:
                q_start_month = 1
            elif month <= 6:
                q_start_month = 4
            elif month <= 9:
                q_start_month = 7
            else:
                q_start_month = 10

            start_date = date(today.year, q_start_month, 1)
            end_date = today
            granularity = "month"

        else:  # "this_year"
            start_date = date(today.year, 1, 1)
            end_date = today
            granularity = "month"

        # Convert to aware datetimes: start inclusive, end inclusive
        start_dt = timezone.make_aware(
            timezone.datetime.combine(start_date, timezone.datetime.min.time())
        )
        end_dt = timezone.make_aware(
            timezone.datetime.combine(end_date, timezone.datetime.max.time())
        )
        return start_dt, end_dt, granularity

    def get(self, request):
        range_code = request.query_params.get("range_code", "this_year")

        start_dt, end_dt, granularity = self._get_range_bounds(range_code)
        start_date = start_dt.date()
        end_date = end_dt.date()

        # Helper: range-aware filtering for datetime fields
        def date_filter_kwargs(field_name: str):
            if range_code == "all_time":
                return {}
            return {
                f"{field_name}__gte": start_dt,
                f"{field_name}__lte": end_dt,
            }

        # ================= KPIs (GLOBAL, RANGE-BASED) =================

        # ---- Base items for this range (non-archived) ----
        if range_code == "all_time":
            items_base = PipelineItem.objects.all()  # Active manager => non-archived
        else:
            items_base = PipelineItem.objects.filter(
                created_at__gte=start_dt,
                created_at__lte=end_dt,
            )

        # Companies that actually have pipeline items in this range
        company_ids_subq = (
            items_base
            .values_list("company_id", flat=True)
            .distinct()
        )

        pipeline_companies_qs = Company.objects.filter(id__in=company_ids_subq)

        total_companies = pipeline_companies_qs.count()
        valid_companies = pipeline_companies_qs.filter(is_validated=True).count()

        # Archived items in range (by created_at window, from all_objects)
        if range_code == "all_time":
            archived_items = (
                PipelineItem.all_objects
                .filter(is_archived=True)
                .count()
            )
        else:
            archived_items = (
                PipelineItem.all_objects
                .filter(
                    is_archived=True,
                    created_at__gte=start_dt,
                    created_at__lte=end_dt,
                )
                .count()
            )

        # ---- EMAIL FUNNEL: Sent vs Delivered ----

        # Emails SENT = items whose emailed_at is within the range
        if range_code == "all_time":
            emailed_items_qs = PipelineItem.objects.filter(
                emailed_at__isnull=False
            )
        else:
            emailed_items_qs = PipelineItem.objects.filter(
                emailed_at__gte=start_dt,
                emailed_at__lte=end_dt,
            )

        emails_sent = emailed_items_qs.count()
        emailed_item_ids = emailed_items_qs.values_list("id", flat=True)

        # Base transitions for email_outreach:delivered
        delivered_base = PipelineTransition.objects.filter(
            to_stage__template__code="email_outreach",
            to_step__template__code="delivered",
        )

        # Restrict delivered transitions to the selected range
        delivered_for_kpi = delivered_base
        if range_code != "all_time":
            delivered_for_kpi = delivered_for_kpi.filter(
                created_at__gte=start_dt,
                created_at__lte=end_dt,
            )

        # Emails DELIVERED = delivered transitions for items that belong to "emailed_items_qs"
        emails_delivered = (
            delivered_for_kpi
            .filter(item_id__in=emailed_item_ids)
            .values("item_id")
            .distinct()
            .count()
        )

        # ---- Calls conducted = items that have at least one ended AiCallSession in range ----
        calls_qs = AiCallSession.objects.filter(status="ended")
        if range_code != "all_time":
            calls_qs = calls_qs.filter(
                ended_at__gte=start_dt,
                ended_at__lte=end_dt,
            )

        calls_conducted = (
            calls_qs
            .values("pipeline_item_id")
            .distinct()
            .count()
        )

        # ---- Shortlisted = items currently in human_review AND created in the selected range ----
        human_review_ids = list(
            PipelineStage.objects.filter(template__code="human_review")
            .values_list("id", flat=True)
        )
        shortlisted_qs = PipelineItem.objects.filter(
            current_stage_id__in=human_review_ids
        )
        if range_code != "all_time":
            shortlisted_qs = shortlisted_qs.filter(
                created_at__gte=start_dt,
                created_at__lte=end_dt,
            )
        shortlisted_companies = shortlisted_qs.count()

        # Conversion = shortlisted items / items that had calls
        conversion_rate_pct = int(
            (shortlisted_companies * 100) / max(calls_conducted or 0, 1)
        )

        # ================= Progress (GLOBAL, range-based) =================

        # Build labels based on granularity
        if granularity == "day":
            # labels per day: YYYY-MM-DD
            labels = []
            cur_date_labels = start_dt.date()
            end_date_labels = end_dt.date()
            while cur_date_labels <= end_date_labels:
                labels.append(cur_date_labels.isoformat())
                cur_date_labels = cur_date_labels + timedelta(days=1)

            def annotate_trunc(field_name: str):
                return TruncDate(field_name)

            def label_key(dt_obj):
                # dt_obj from TruncDate may already be a date, or a datetime in some DBs.
                if hasattr(dt_obj, "date"):  # datetime-like
                    return dt_obj.date().isoformat()
                return dt_obj.isoformat()  # already a date

        else:  # month
            # labels per month: YYYY-MM-01
            month0 = start_dt.replace(day=1, hour=0, minute=0, second=0, microsecond=0)
            labels = []
            cur = month0
            while cur <= end_dt:
                labels.append(cur.date().isoformat())
                cur = self._shift_months(cur, 1)

            def annotate_trunc(field_name: str):
                return TruncMonth(field_name)

            def label_key(dt_obj):
                # TruncMonth usually returns a datetime, but be defensive:
                if hasattr(dt_obj, "date"):
                    return dt_obj.date().isoformat()
                return dt_obj.isoformat()

        def bucketize(grouped_rows):
            """
            Map {bucket -> count} to the fixed labels list in order.
            grouped_rows: rows with "m" (date/datetime) and "c"
            """
            m = defaultdict(int)
            for r in grouped_rows:
                key = label_key(r["m"])
                m[key] = r["c"]
            return [int(m.get(lbl, 0)) for lbl in labels]

        # email_outreach: by created_at in range (delivered transitions)
        q_email = (
            delivered_base.filter(
                created_at__gte=start_dt,
                created_at__lte=end_dt,
            )
            .annotate(m=annotate_trunc("created_at"))
            .values("m")
            .annotate(c=Count("item_id", distinct=True))
        )

        # ai_call: ended sessions, distinct items per bucket
        q_call = (
            AiCallSession.objects.filter(
                status="ended",
                ended_at__isnull=False,
                ended_at__gte=start_dt,
                ended_at__lte=end_dt,
            )
            .annotate(m=annotate_trunc("ended_at"))
            .values("m")
            .annotate(c=Count("pipeline_item_id", distinct=True))
        )

        # ai_analysis: transitions INTO ai_analysis in range
        ai_analysis_ids = list(
            PipelineStage.objects.filter(template__code=self.AI_ANALYSIS_CODE)
            .values_list("id", flat=True)
        )
        if ai_analysis_ids:
            q_ai_analysis = (
                PipelineTransition.objects.filter(
                    to_stage_id__in=ai_analysis_ids,
                    created_at__gte=start_dt,
                    created_at__lte=end_dt,
                )
                .annotate(m=annotate_trunc("created_at"))
                .values("m")
                .annotate(c=Count("item_id", distinct=True))
            )
            ai_analysis_series = bucketize(q_ai_analysis)
        else:
            ai_analysis_series = [0] * len(labels)

        progress = {
            "labels": labels,
            "series": {
                "email_outreach": bucketize(q_email),
                "ai_call": bucketize(q_call),
                "ai_analysis": ai_analysis_series,
            },
            "granularity": granularity,
        }

        # ================= Sector breakdown (RANGE-BASED) =================

        def compute_sector_breakdown():
            """
            Returns:
            {
              "total": <int>,  # companies with non-empty sector (in range)
              "buckets": [
                {"label": "Tech", "count": 10, "pct": 25.0},
                ...,
                {"label": "Others", "count": 7, "pct": 17.5}
              ]
            }
            """
            qs = (
                Company.objects
                .filter(pipeline_items__isnull=False)
                .exclude(sector__isnull=True)
                .exclude(sector__exact="")
            )

            # Restrict to companies whose pipeline_items are in the date range
            if range_code != "all_time":
                qs = qs.filter(
                    pipeline_items__created_at__gte=start_dt,
                    pipeline_items__created_at__lte=end_dt,
                )

            qs = (
                qs.values("sector")
                .annotate(c=Count("id", distinct=True))  # count distinct companies per sector
                .order_by("-c")
            )

            rows = list(qs)
            total = sum(r["c"] for r in rows)
            if total == 0:
                return {"total": 0, "buckets": []}

            top = rows[:5]
            top_total = sum(r["c"] for r in top)
            others_count = max(total - top_total, 0)

            def pct(count: int) -> float:
                return (count * 100.0) / total if total else 0.0

            buckets = [
                {
                    "label": r["sector"] or "Unknown",
                    "count": int(r["c"]),
                    "pct": round(pct(r["c"]), 1),
                }
                for r in top
            ]

            if others_count > 0:
                buckets.append(
                    {
                        "label": "Others",
                        "count": int(others_count),
                        "pct": round(pct(others_count), 1),
                    }
                )

            return {
                "total": int(total),
                "buckets": buckets,
            }

        sector_breakdown = compute_sector_breakdown()

        # ================= Recent Activity (GLOBAL, capped to last 30 days) =================
        max_days = 30
        cutoff = max(start_dt, timezone.now() - timedelta(days=max_days))

        events = []

        # Files (uploaded_at)
        files = (
            FileUpload.objects.only("file", "uploaded_at")
            .filter(uploaded_at__gte=cutoff, uploaded_at__lte=end_dt)
            .order_by("-uploaded_at")[:3]
        )
        for f in files:
            file_name = (getattr(f.file, "name", "") or "").split("/")[-1] or "file"
            ts = f.uploaded_at.isoformat() if getattr(f, "uploaded_at", None) else None
            events.append(
                {
                    "type": "file",
                    "title": "File uploaded",
                    "detail": file_name,
                    "ts": ts,
                }
            )

        # Emails (emailed_at)
        emails = (
            PipelineItem.objects.filter(
                emailed_at__isnull=False,
                emailed_at__gte=cutoff,
                emailed_at__lte=end_dt,
            )
            .order_by("-emailed_at")
            .values("id", "emailed_at")[:5]
        )
        for e in emails:
            events.append(
                {
                    "type": "email",
                    "title": "Email campaign sent",
                    "detail": f"Pipeline item emailed",
                    "ts": e["emailed_at"].isoformat() if e["emailed_at"] else None,
                }
            )

        # Calls (updated_at)
        calls = (
            AiCallSession.objects.filter(
                updated_at__gte=cutoff,
                updated_at__lte=end_dt,
            )
            .order_by("-updated_at")
            .values("status", "updated_at")[:5]
        )
        for c in calls:
            label = (
                "AI call completed"
                if c["status"] == "ended"
                else f"AI call {c['status']}"
            )
            events.append(
                {
                    "type": "call",
                    "title": label,
                    "detail": "",
                    "ts": c["updated_at"].isoformat() if c["updated_at"] else None,
                }
            )

        # Pipeline transitions (created_at)
        transitions = (
            PipelineTransition.objects.select_related("to_stage")
            .filter(created_at__gte=cutoff, created_at__lte=end_dt)
            .order_by("-created_at")[:5]
        )
        for t in transitions:
            stage_name = t.to_stage.name if t.to_stage_id else "Unknown stage"
            events.append(
                {
                    "type": "pipeline",
                    "title": "Pipeline updated",
                    "detail": f"Moved to {stage_name}",
                    "ts": t.created_at.isoformat() if t.created_at else None,
                }
            )

        # Merge & trim
        events.sort(key=lambda x: x["ts"] or "", reverse=True)
        recent_activity = events[:10]

        # ---- KPI percentage helpers (need total_companies ready) ----
        def safe_pct(num, denom):
            return round((num * 100) / denom, 2) if denom else 0.00

        def pct_total(num):
            return safe_pct(num, total_companies)

        # Missed email/call funnel
        missed_emails = max(emails_sent - emails_delivered, 0)
        missed_calls = max(emails_delivered - calls_conducted, 0)
        missed_total = int(missed_emails + missed_calls)

        # ============================================================
        # PERFORMANCE SECTION (MERGED FROM GlobalReportsCallStats)
        # ============================================================

        # BASE CALL QUERY: Completed call sessions in date range
        sessions_perf = (
            AiCallSession.objects
            .filter(status="ended")
            .select_related(
                "pipeline_item__company",
                "pipeline_item__current_stage__template",
            )
        )
        if range_code != "all_time":
            sessions_perf = sessions_perf.filter(
                ended_at__date__gte=start_date,
                ended_at__date__lte=end_date,
            )

        shortlisted_q = Q(
            pipeline_item__current_stage__template__code=HUMAN_REVIEW_STAGE_CODE
        )

        # 1. PERFORMANCE TREND (daily conversion rate)
        daily_stats = (
            sessions_perf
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
            total_c = row["total_calls"]
            shortlisted_c = row["shortlisted_calls"]
            rate = (shortlisted_c / total_c * 100.0) if total_c else 0.0

            trend_points.append({
                "date": row["day"].isoformat(),
                "conversion_rate": round(rate, 1),
            })

        trend = {
            "granularity": "day",
            "points": trend_points,
        }

        # 2. TOP PERFORMING SECTOR
        sector_rows = (
            sessions_perf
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
            total_c = r["total_calls"]
            shortlisted_c = r["shortlisted_calls"]

            rate = (shortlisted_c / total_c * 100.0) if total_c else 0.0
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
                    if total_shortlisted_across_sectors else 0.0,
                    1,
                ),
                "total_calls": best_sector_obj["total_calls"],
                "shortlisted_calls": best_sector_obj["shortlisted_calls"],
            }
        else:
            top_sector = None

        # 3. QUALITY SCORE
        score_qs = CompanyCallScore.objects.all()
        if range_code != "all_time":
            score_qs = score_qs.filter(
                created_at__date__gte=start_date,
                created_at__date__lte=end_date,
            )

        total_scored = score_qs.count()
        # threshold kept as 10, same as your updated reports API
        passed = score_qs.filter(weighted_sum__gte=10).count()

        quality_pct = (passed / total_scored * 100.0) if total_scored else 0.0

        quality_score = {
            "quality_pct": round(quality_pct, 1),
            "total_scored_calls": total_scored,
            # name kept same as original API (even though threshold is 10)
            "calls_with_score_above_20": passed,
        }

        # 4. CALL CONVERSION = Email → Call ratio
        # Reuse the same emailed_items_qs used for KPI emails_sent
        email_count_perf = emails_sent
        call_count_perf = sessions_perf.count()

        call_conversion_pct = (
            call_count_perf / email_count_perf * 100.0
            if email_count_perf else 0.0
        )

        call_conversion = {
            "conversion_pct": round(call_conversion_pct, 1),
            "emails_sent": email_count_perf,
            "calls_happened": call_count_perf,
        }

        performance_block = {
            "trend": trend,
            "kpis": {
                "top_sector": top_sector,
                "quality_score": quality_score,
                "call_conversion": call_conversion,
            },
        }

        # ================= FINAL PAYLOAD =================
        payload = {
            "kpis": {
                "total_companies": int(total_companies),
                "valid_companies": int(valid_companies),

                "emails_sent": int(emails_sent),
                "emails_delivered": int(emails_delivered),
                "calls_conducted": int(calls_conducted),
                "conversion_rate_pct": int(conversion_rate_pct),
                "shortlisted_companies": int(shortlisted_companies),
                "archived_companies": int(archived_items),

                "missed_companies": int(missed_total),
                "missed_emails": int(missed_emails),
                "missed_calls": int(missed_calls),

                "valid_companies_pct": safe_pct(valid_companies, total_companies),
                "emails_sent_pct": safe_pct(emails_sent, total_companies),
                "emails_delivered_pct": safe_pct(emails_delivered, total_companies),
                "calls_conducted_pct": safe_pct(calls_conducted, emails_delivered),
                "shortlisted_companies_pct": safe_pct(shortlisted_companies, calls_conducted),
                "missed_emails_pct": safe_pct(missed_emails, emails_sent),

                "missed_companies_pct": safe_pct(missed_total, emails_sent),

                "valid_companies_pct_total": pct_total(valid_companies),
                "emails_sent_pct_total": pct_total(emails_sent),
                "emails_delivered_pct_total": pct_total(emails_delivered),
                "calls_conducted_pct_total": pct_total(calls_conducted),
                "shortlisted_companies_pct_total": pct_total(shortlisted_companies),
                "missed_companies_pct_total": pct_total(missed_total),
            },
            "sector_breakdown": sector_breakdown,
            "progress": progress,
            "recent_activity": recent_activity,
            "performance": performance_block,
            "range": range_code,
        }

        return Response(payload)
