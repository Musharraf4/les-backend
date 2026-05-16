# company_pipeline/models/sendgrid_batch.py
from __future__ import annotations
import uuid
from django.db import models
from django.db import connection
from storages.backends.s3boto3 import S3Boto3Storage
from django.db.utils import ProgrammingError, OperationalError


class EmailBatch(models.Model):
    """
    One logical 'daily' batch for EMAIL_OUTREACH (or any stage_code),
    holding up to N recipients (e.g., 10/day), scheduled via SendGrid.
    """
    id = models.UUIDField(primary_key=True, default=uuid.uuid4, editable=False)
    pipeline = models.ForeignKey(
        "company_pipeline.Pipeline",
        on_delete=models.CASCADE,
        related_name="email_batches",
        null=True,
        blank=True,
        db_index=True,
    )
    # Which logical stage this batch belongs to (e.g., 'email_outreach')
    stage_code = models.CharField(max_length=50, db_index=True)

    # Local calendar day we planned for (Asia/Karachi as in settings)
    scheduled_for = models.DateField(db_index=True)

    # When SendGrid should actually send (epoch moment converted to UTC by API client)
    send_at = models.DateTimeField(db_index=True)

    # Returned from POST /v3/mail/batch
    sendgrid_batch_id = models.CharField(max_length=64, unique=True, db_index=True)

    # Counts/tracking (optional but handy in admin)
    planned_count = models.PositiveIntegerField(default=0)
    queued_count  = models.PositiveIntegerField(default=0)
    processed_count = models.PositiveIntegerField(default=0)
    delivered_count = models.PositiveIntegerField(default=0)
    bounced_count   = models.PositiveIntegerField(default=0)

    # Lifecycle
    status = models.CharField(
        max_length=20,
        choices=[
            ("planned", "Planned"),       # created locally, not yet fully queued
            ("queued", "Queued"),         # all recipients POSTed to /mail/send
            ("processing", "Processing"), # webhook saw 'processed'
            ("completed", "Completed"),   # webhook saw all final events
            ("paused", "Paused"),         # optional: if you ever cancel/pause
            ("error", "Error"),
        ],
        default="planned",
        db_index=True,
    )

    created_at = models.DateTimeField(auto_now_add=True)
    updated_at = models.DateTimeField(auto_now=True)

    class Meta:
        indexes = [
            models.Index(fields=["stage_code", "scheduled_for"]),
            models.Index(fields=["status", "scheduled_for"]),

        ]

    def mark_counts(self, *, inc_processed=0, inc_delivered=0, inc_bounced=0):
        if inc_processed:
            self.processed_count = models.F("processed_count") + inc_processed
        if inc_delivered:
            self.delivered_count = models.F("delivered_count") + inc_delivered
        if inc_bounced:
            self.bounced_count = models.F("bounced_count") + inc_bounced
        self.save(update_fields=["processed_count", "delivered_count", "bounced_count", "updated_at"])

    def __str__(self):
        return f"{self.scheduled_for} · {self.stage_code} · {self.sendgrid_batch_id}"



class GlobalConfig(models.Model):
    email_quota = models.IntegerField(default=0)
    conversion_rate = models.IntegerField(default=0)
    file_template = models.FileField(upload_to="file_template/",storage=S3Boto3Storage(), null=True, blank=True)
    email_outreach_attachment = models.FileField(
        upload_to="email_outreach/",storage=S3Boto3Storage(), null=True, blank=True,
        help_text="This file will be attached to every outreach email.",
    )

    class Meta:
        verbose_name = "Global Config"
        verbose_name_plural = "Global Config"

    def __str__(self):
        return "Global Config"

    @classmethod
    def get_solo(cls) -> "GlobalConfig":
        obj, _ = cls.objects.get_or_create(id=1)
        return obj

    @classmethod
    def table_exists(cls) -> bool:
        try:
            with connection.cursor() as cur:
                return cls._meta.db_table in connection.introspection.table_names()
        except Exception:
            # During migrate/checks some backends may not be ready; treat as missing
            return False

    @classmethod
    def safe_daily_quota(cls, default: int = 10) -> int:
        """
        Read quota without crashing during startup/migrations.
        Falls back to default if table doesn't exist or DB not ready.
        """
        try:
            if not cls.table_exists():
                return default
            return int((cls.get_solo().email_quota or default))
        except (ProgrammingError, OperationalError, ValueError, TypeError):
            return default