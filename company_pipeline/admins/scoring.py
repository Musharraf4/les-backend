# company_pipeline/admin_links.py
from django.contrib import admin
from django.conf import settings
from django.utils.html import format_html
from django.utils import timezone

from company_pipeline.models.ai_calling import AiCallLink, AiCallSession
from company_pipeline.models.scoring import CompanyScoreLink, CompanyCallScore


# --------- Helper badge renderers ---------

def _click_badge(clicks: int) -> str:
    """
    Render a small colored badge for click count.
    0  → gray
    1–4 → blue
    5+ → green
    """
    if not clicks:
        color = "#6b7280"  # gray-500
    elif clicks < 5:
        color = "#3b82f6"  # blue-500
    else:
        color = "#16a34a"  # green-600

    return format_html(
        '<span style="display:inline-block;min-width:24px;padding:2px 8px;'
        'border-radius:999px;font-size:11px;font-weight:600;'
        'color:#ffffff;background-color:{};text-align:center;">{}</span>',
        color,
        clicks or 0,
    )


def _datetime_badge(dt) -> str:
    if not dt:
        return format_html('<span style="color:#9ca3af;font-size:11px;">—</span>')
    # You can use localtime if you want:
    dt_disp = timezone.localtime(dt)
    return format_html(
        '<span style="font-size:11px;color:#4b5563;">{}</span>',
        dt_disp.strftime("%Y-%m-%d %H:%M"),
    )


# --------- AiCallLink Admin ---------

class AiCallLinkAdmin(admin.ModelAdmin):
    list_display = (
        "company_name",
        "pipeline_item_id_short",
        "token_short",
        "clicks_display",
        "first_click_display",
        "last_click_display",
        "public_link",
        "created_at",
    )
    list_filter = ("company__sector", "created_at")
    search_fields = ("company__target_name", "company__email", "pipeline_item__id", "token")
    readonly_fields = (
        "pipeline_item",
        "company",
        "token",
        "created_at",
        "click_count",
        "first_clicked_at",
        "last_clicked_at",
    )
    ordering = ("-created_at",)

    def company_name(self, obj: AiCallLink):
        return obj.company.target_name
    company_name.short_description = "Company"

    def pipeline_item_id_short(self, obj: AiCallLink):
        return str(obj.pipeline_item_id)[:8]
    pipeline_item_id_short.short_description = "Pipeline Item"

    def token_short(self, obj: AiCallLink):
        return format_html("<code>{}</code>", obj.token[:10] + "…")
    token_short.short_description = "Token"

    def clicks_display(self, obj: AiCallLink):
        return _click_badge(obj.click_count)
    clicks_display.short_description = "Clicks"
    clicks_display.allow_tags = True

    def first_click_display(self, obj: AiCallLink):
        return _datetime_badge(obj.first_clicked_at)
    first_click_display.short_description = "First click"

    def last_click_display(self, obj: AiCallLink):
        return _datetime_badge(obj.last_clicked_at)
    last_click_display.short_description = "Last click"

    def public_link(self, obj: AiCallLink):
        """
        Frontend call link – adjust base URL if needed.
        """
        base = getattr(
            settings,
            "AI_CALL_BASE_URL",
            "https://introact.grayphite.com/ai-call/t",
        )
        url = f"{base.rstrip('/')}/{obj.token}/"
        return format_html(
            '<a href="{}" target="_blank" '
            'style="font-size:11px;padding:4px 10px;border-radius:999px;'
            'background:#111827;color:#f9fafb;text-decoration:none;">Open</a>',
            url,
        )
    public_link.short_description = "Call link"


# --------- CompanyScoreLink Admin ---------

class CompanyScoreLinkAdmin(admin.ModelAdmin):
    list_display = (
        "company_name",
        "pipeline_item_id_short",
        "score_summary",
        "clicks_display",
        "first_click_display",
        "last_click_display",
        "scorecard_link",
        "created_at",
    )
    list_filter = ("company__sector", "created_at")
    search_fields = ("company__target_name", "company__email", "pipeline_item__id", "token")
    readonly_fields = (
        "score",
        "pipeline_item",
        "company",
        "token",
        "file_url",
        "created_at",
        "click_count",
        "first_clicked_at",
        "last_clicked_at",
    )
    ordering = ("-created_at",)

    def company_name(self, obj: CompanyScoreLink):
        return obj.company.target_name
    company_name.short_description = "Company"

    def pipeline_item_id_short(self, obj: CompanyScoreLink):
        return str(obj.pipeline_item_id)[:8]
    pipeline_item_id_short.short_description = "Pipeline Item"

    def score_summary(self, obj: CompanyScoreLink):
        if not obj.score:
            return format_html(
                '<span style="color:#9ca3af;font-size:11px;">No score</span>'
            )

        # PRE–FORMAT the number safely
        score_value = obj.score.score_index_0to100
        formatted = f"{score_value:.1f}"

        return format_html(
            '<span style="font-size:12px;">Score: <strong>{}</strong></span>',
            formatted,
        )

    score_summary.short_description = "Score"

    def clicks_display(self, obj: CompanyScoreLink):
        return _click_badge(obj.click_count)
    clicks_display.short_description = "Clicks"
    clicks_display.allow_tags = True

    def first_click_display(self, obj: CompanyScoreLink):
        return _datetime_badge(obj.first_clicked_at)
    first_click_display.short_description = "First click"

    def last_click_display(self, obj: CompanyScoreLink):
        return _datetime_badge(obj.last_clicked_at)
    last_click_display.short_description = "Last click"

    def scorecard_link(self, obj: CompanyScoreLink):
        """
        Same tracking URL you used in score emails.
        """
        if not obj.token:
            return format_html('<span style="color:#9ca3af;font-size:11px;">—</span>')

        base = getattr(
            settings,
            "SCORE_TRACKING_BASE_URL",
            "https://introact.grayphite.com/company/score/track",
        )
        url = f"{base.rstrip('/')}/{obj.token}/"

        return format_html(
            '<a href="{}" target="_blank" '
            'style="font-size:11px;padding:4px 10px;border-radius:999px;'
            'background:#2563eb;color:#ffffff;text-decoration:none;">Open scorecard</a>',
            url,
        )
    scorecard_link.short_description = "Scorecard"


# (Optional) You can also make sessions/scores a bit nicer:

class AiCallSessionAdmin(admin.ModelAdmin):
    list_display = (
        "company_name",
        "status",
        "started_at",
        "ended_at",
        "pipeline_item_id_short",
        "vapi_call_id",
    )
    list_filter = ("status", "created_at")
    search_fields = ("company__target_name", "company__email", "pipeline_item__id", "vapi_call_id")
    ordering = ("-created_at",)

    def company_name(self, obj: AiCallSession):
        return obj.company.target_name
    company_name.short_description = "Company"

    def pipeline_item_id_short(self, obj: AiCallSession):
        return str(obj.pipeline_item_id)[:8]
    pipeline_item_id_short.short_description = "Pipeline Item"


class CompanyCallScoreAdmin(admin.ModelAdmin):
    list_display = (
        "company_name",
        "score_index_0to100",
        "score_quality_0to1",
        "coverage_0to1",
        "created_at",
    )
    list_filter = ("created_at",)
    search_fields = ("company__target_name", "company__email", "pipeline_item__id")
    ordering = ("-created_at",)

    def company_name(self, obj: CompanyCallScore):
        return obj.company.target_name
    company_name.short_description = "Company"
