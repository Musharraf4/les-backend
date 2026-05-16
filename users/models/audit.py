# core/models.py (or audit/models.py)
from django.db import models
from django.contrib.contenttypes.models import ContentType
from django.contrib.contenttypes.fields import GenericForeignKey
from django.conf import settings


class GlobalHistoryEntry(models.Model):
    """
    Single table that collects history from ALL models
    using django-simple-history records.
    """

    # What object changed
    content_type = models.ForeignKey(ContentType, on_delete=models.CASCADE)
    object_id = models.CharField(max_length=64)
    content_object = GenericForeignKey("content_type", "object_id")

    # Basic info
    app_label = models.CharField(max_length=50)
    model_name = models.CharField(max_length=50)
    object_repr = models.TextField()

    # History meta
    history_type = models.CharField(max_length=1)  # '+', '~', '-'
    history_date = models.DateTimeField()
    history_user = models.ForeignKey(
        settings.AUTH_USER_MODEL,
        null=True,
        blank=True,
        on_delete=models.SET_NULL,
        related_name="global_history_entries",
    )

    # NEW: original model's user field (if exists)
    object_user = models.ForeignKey(
        settings.AUTH_USER_MODEL,
        null=True,
        blank=True,
        on_delete=models.SET_NULL,
        related_name="global_history_objects",
    )

    # Diff
    changes = models.JSONField(default=dict)

    created_at = models.DateTimeField(auto_now_add=True)

    class Meta:
        ordering = ["-history_date"]
        indexes = [
            models.Index(fields=["app_label", "model_name"]),
            models.Index(fields=["history_date"]),
        ]

    def __str__(self):
        return f"[{self.app_label}.{self.model_name}] {self.object_repr} ({self.history_type})"
