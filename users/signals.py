# users/signals.py
import json

from uuid import UUID
from decimal import Decimal
from datetime import date, datetime
from django.dispatch import receiver
from django.contrib.contenttypes.models import ContentType

from django.db import models
from django.db.models.fields.files import FieldFile


from simple_history.signals import post_create_historical_record

from .models.audit import GlobalHistoryEntry


def _json_safe(value):
    """
    Convert values to JSON-serializable types for GlobalHistoryEntry.changes.
    """

    # --- Specific Django / Python types ---
    if isinstance(value, UUID):
        return str(value)
    if isinstance(value, (date, datetime)):
        return value.isoformat()
    if isinstance(value, Decimal):
        # or str(value) if you prefer exact precision
        return float(value)
    if isinstance(value, models.Model):
        # represent related objects by PK
        return value.pk
    if isinstance(value, FieldFile):
        # file field: store just the path/name
        return value.name

    # --- Collections (recurse) ---
    if isinstance(value, (list, tuple, set)):
        return [_json_safe(v) for v in value]
    if isinstance(value, dict):
        return {str(k): _json_safe(v) for k, v in value.items()}

    # --- Fallback: if JSON can handle it, return as-is; otherwise str(...) ---
    try:
        json.dumps(value)
        return value
    except TypeError:
        return str(value)



def build_changes(history_instance):
    """
    Build a dict of field-level changes.

    Handles:
    - Create (+):     None → new
    - Delete (-):     old  → None
    - First update (~ with no prev_record): None → new
    - Normal update (~ with prev_record):   old  → new

    Ensures all values are JSON-serializable.
    """

    fields = [
        f for f in history_instance._meta.fields
        if not f.name.startswith("history_")
    ]

    prev = getattr(history_instance, "prev_record", None)
    history_type = history_instance.history_type
    changes = {}

    # --- CREATE ---
    if history_type == "+":
        for f in fields:
            name = f.name
            new = getattr(history_instance, name, None)
            if new not in (None, "", False, 0):
                changes[name] = {
                    "old": None,
                    "new": _json_safe(new),
                }
        return changes

    # --- DELETE ---
    if history_type == "-":
        for f in fields:
            name = f.name
            old = getattr(history_instance, name, None)
            if old not in (None, "", False, 0):
                changes[name] = {
                    "old": _json_safe(old),
                    "new": None,
                }
        return changes

    # --- UPDATE WITH PREVIOUS RECORD ---
    if prev is not None:
        for f in fields:
            name = f.name
            old = getattr(prev, name, None)
            new = getattr(history_instance, name, None)
            if old != new:
                changes[name] = {
                    "old": _json_safe(old),
                    "new": _json_safe(new),
                }
        return changes

    # --- FIRST UPDATE (no prev_record) ---
    for f in fields:
        name = f.name
        new = getattr(history_instance, name, None)
        if new not in (None, "", False, 0):
            changes[name] = {
                "old": None,
                "new": _json_safe(new),
            }

    return changes



@receiver(post_create_historical_record)
def create_global_history(sender, **kwargs):
    """
    Called for *every* django-simple-history record for *every* model
    that uses HistoricalRecords().
    """
    history_instance = kwargs["history_instance"]
    history_date = kwargs["history_date"]
    history_user = kwargs.get("history_user")

    # Real model instance (the "live" object)
    model_instance = history_instance.instance
    model_class = model_instance.__class__
    pk = model_instance.pk

    content_type = ContentType.objects.get_for_model(model_class)

    # Try to capture the object's own user field if it exists
    object_user = None
    if hasattr(model_instance, "user_id"):
        object_user = model_instance.user
    raw_changes = build_changes(history_instance)

    # FINAL JSON SANITIZATION (required for UUIDs in nested locations)
    safe_changes = json.loads(
        json.dumps(raw_changes, default=str)
    )
    GlobalHistoryEntry.objects.create(
        content_type=content_type,
        object_id=str(pk),
        app_label=model_class._meta.app_label,
        model_name=model_class._meta.model_name,
        object_repr=str(model_instance),
        history_type=history_instance.history_type,  # ✅ get from history_instance
        history_date=history_date,
        history_user=history_user,
        object_user=object_user,
        changes=safe_changes,  # <<<<< FIX
    )
