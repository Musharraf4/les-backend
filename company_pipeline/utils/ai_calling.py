# company_pipeline/utils/ai_calling.py
from django.conf import settings
from django.urls import reverse
from company_pipeline.models.ai_calling import AiCallLink

def get_or_create_ai_call_link(item) -> AiCallLink:
    # One-time: if exists, return; else create exactly one
    link = getattr(item, "ai_call_link", None)
    if link:
        return link
    return AiCallLink.objects.create(pipeline_item=item, company=item.company)

def build_tracking_path(link: AiCallLink) -> str:
    # Relative path (useful if your emailer builds absolute)
    return reverse("ai_call_track_redirect", kwargs={"token": link.token})

def build_tracking_absolute(link: AiCallLink) -> str:
    # Absolute URL for emails
    base = (settings.BACKEND_BASE_URL or "").rstrip("/")
    return f"{base}{build_tracking_path(link)}"

def frontend_widget_url(token: str) -> str:
    base = settings.FRONTEND_BASE_URL.rstrip("/")
    return f"{base}/ai-call/?token={token}"

def frontend_widget_url_eleven_labs(token:str, title:str) -> str:
    base = settings.FRONTEND_BASE_URL.rstrip("/")
    return f"{base}/ai-call-el/?token={token}&title={title}"
