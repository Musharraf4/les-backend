# company_pipeline/models/ai_calling.py
from __future__ import annotations
import uuid, secrets
from django.db import models
from django.utils import timezone
from company_pipeline.models import PipelineItem
from users.models.company import Company

def _token() -> str:
    return secrets.token_urlsafe(24).replace("_", "").replace("-", "")

class AiCallLink(models.Model):
    """
    Exactly ONE link per PipelineItem.
    Email CTA points to /ai-call/t/<token> (backend redirects to React).
    """
    id = models.UUIDField(primary_key=True, default=uuid.uuid4, editable=False)
    pipeline_item = models.OneToOneField(  # <— ONE-TIME link guarantee
        PipelineItem, on_delete=models.CASCADE, related_name="ai_call_link"
    )
    company = models.ForeignKey(Company, on_delete=models.CASCADE, related_name="ai_call_links")
    token = models.CharField(max_length=64, unique=True, db_index=True, default=_token)
    created_at = models.DateTimeField(auto_now_add=True)

    # click analytics
    click_count = models.PositiveIntegerField(default=0)
    first_clicked_at = models.DateTimeField(null=True, blank=True)
    last_clicked_at = models.DateTimeField(null=True, blank=True)

    def mark_clicked(self):
        now = timezone.now()
        if not self.first_clicked_at:
            self.first_clicked_at = now
        self.last_clicked_at = now
        self.click_count = (self.click_count or 0) + 1
        self.save(update_fields=["first_clicked_at", "last_clicked_at", "click_count"])

    def __str__(self):
        return f"{self.company.target_name} · {self.pipeline_item_id} · {self.token}"


class AiCallSession(models.Model):
    """
    One record per web-call attempt. Created by React via /api/ai-call/session/init.
    """
    id = models.UUIDField(primary_key=True, default=uuid.uuid4, editable=False)
    link = models.ForeignKey(AiCallLink, on_delete=models.CASCADE, related_name="sessions")
    pipeline_item = models.ForeignKey(PipelineItem, on_delete=models.CASCADE, related_name="ai_call_sessions")
    company = models.ForeignKey(Company, on_delete=models.CASCADE, related_name="ai_call_sessions")

    vapi_call_id = models.CharField(max_length=120, null=True, blank=True, unique=True, db_index=True)
    status = models.CharField(
        max_length=20,
        choices=[("initiated","Initiated"),("started","Started"),("ended","Ended"),("error","Error")],
        default="initiated",
        db_index=True,
    )
    started_at = models.DateTimeField(null=True, blank=True)
    ended_at   = models.DateTimeField(null=True, blank=True)

    transcript_text = models.TextField(blank=True, default="")
    transcript_json = models.JSONField(blank=True, default=dict)
    meta = models.JSONField(blank=True, default=dict)

    created_at = models.DateTimeField(auto_now_add=True)
    updated_at = models.DateTimeField(auto_now=True)

    def append_transcript(self, text: str, json_piece=None):
        if text:
            self.transcript_text = (self.transcript_text + ("\n" if self.transcript_text else "") + text)
        if json_piece:
            chunks = self.transcript_json.get("chunks", [])
            chunks.append(json_piece)
            self.transcript_json["chunks"] = chunks
        self.save(update_fields=["transcript_text","transcript_json","updated_at"])

    def __str__(self):
        return f"{self.company.target_name} · {self.status} · {self.vapi_call_id or 'no-call-id'}"
