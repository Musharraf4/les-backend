# company_pipeline/models/scoring.py
from __future__ import annotations
import uuid
from django.db import models
from django.utils import timezone

from storages.backends.s3boto3 import S3Boto3Storage

from company_pipeline.models import PipelineItem
from company_pipeline.models.ai_calling import AiCallSession, _token
from users.models.company import Company

class CompanyCallScore(models.Model):
    """
    One scored snapshot from a call transcript (or any analysis run).
    Store both the raw extraction and the computed per-metric scores.
    """
    id = models.UUIDField(primary_key=True, default=uuid.uuid4, editable=False)

    company = models.ForeignKey(Company, on_delete=models.CASCADE, related_name="deal_scores")
    pipeline_item = models.ForeignKey(PipelineItem, on_delete=models.SET_NULL, null=True, blank=True, related_name="deal_scores")
    session = models.OneToOneField(  # prevent double-scoring the same call
        AiCallSession, on_delete=models.SET_NULL, null=True, blank=True, related_name="deal_score"
    )

    # Persist the transcript snapshot that was used
    transcript_text = models.TextField(blank=True, default="")

    # Raw fields extracted from LLM (or rules), exactly as returned by the extractor
    extracted = models.JSONField(blank=True, default=dict)

    # Per-metric scoring details: { metric: {raw, score_1to3, weight, weighted} }
    metrics = models.JSONField(blank=True, default=dict)

    # Totals
    weights_sum = models.FloatField(default=0)
    weighted_sum = models.FloatField(default=0)
    score_quality_0to1 = models.FloatField(default=0)
    score_index_0to100 = models.FloatField(default=0)

    # Convenience copies for card fields
    ebitda = models.CharField(max_length=128, blank=True, default=True)
    sales = models.CharField(max_length=128, blank=True, default="")
    expected_value = models.CharField(max_length=128, blank=True, default="")
    capital_required = models.CharField(max_length=128, blank=True, default="")
    coverage_0to1 = models.FloatField(default=1.0)  # NEW FIELD


    pdf_url = models.FileField(storage=S3Boto3Storage(), upload_to="uploads/scorecards/", null=True, blank=True)

    created_at = models.DateTimeField(default=timezone.now, db_index=True)

    class Meta:
        indexes = [
            models.Index(fields=["company", "created_at"]),
            models.Index(fields=["pipeline_item", "created_at"])
        ]

    def __str__(self):
        return f"{self.company.target_name} · score {self.score_index_0to100}"



class CompanyScoreLink(models.Model):
    """
    One tracked link per CompanyCallScore.
    When user clicks the email link, we increment click counters and redirect to frontend.
    """
    id = models.UUIDField(primary_key=True, default=uuid.uuid4, editable=False)
    score = models.OneToOneField(
        CompanyCallScore,
        on_delete=models.CASCADE,
        related_name="score_link",
    )
    pipeline_item = models.ForeignKey(
        PipelineItem,
        on_delete=models.CASCADE,
        related_name="score_links",
    )
    company = models.ForeignKey(
        Company,
        on_delete=models.CASCADE,
        related_name="score_links",
    )

    token = models.CharField(max_length=64, unique=True, db_index=True, default=_token)
    file_url = models.TextField(blank=True, default="")

    click_count = models.PositiveIntegerField(default=0)
    first_clicked_at = models.DateTimeField(null=True, blank=True)
    last_clicked_at = models.DateTimeField(null=True, blank=True)

    created_at = models.DateTimeField(auto_now_add=True)

    class Meta:
        indexes = [
            models.Index(fields=["token"]),
            models.Index(fields=["company"]),
        ]

    def mark_clicked(self):
        now = timezone.now()
        if not self.first_clicked_at:
            self.first_clicked_at = now
        self.last_clicked_at = now
        self.click_count = (self.click_count or 0) + 1
        self.save(update_fields=["first_clicked_at", "last_clicked_at", "click_count"])

    def __str__(self):
        return f"{self.company.target_name} · score={self.score_id} · {self.token}"