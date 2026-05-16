# company_pipeline/scheduling.py
from __future__ import annotations
import datetime
from typing import List, Optional, Tuple

from django.conf import settings
from django.db import transaction, connection
from django.utils import timezone

from company_pipeline.models import PipelineItem, Pipeline
from company_pipeline.models.quota import EmailBatch, GlobalConfig
from company_pipeline.integrations.sendgrid import create_batch_id
from .tasks import send_batch_task

STAGE_CODE_VALIDATION = "data_validation"
BATCH_STAGE_CODE = "email_outreach"

# ----------------------------
# TEST MODE TOGGLE (minutes)
# None  => daily mode (prod)
# int N => slot mode of N min
# ----------------------------
FAST_TEST_MINUTES: Optional[int] = getattr(settings, "FAST_TEST_MINUTES", None)
# Example for testing in settings.py:
# FAST_TEST_MINUTES = 2


# ============================
# Common helpers
# ============================

def get_daily_quota() -> int:
    try:
        q = GlobalConfig.safe_daily_quota(default=10)  # if implemented
        return max(1, int(q))
    except Exception:
        try:
            q = GlobalConfig.objects.values_list("daily_quota", flat=True).first() or 10
            return max(1, int(q))
        except Exception:
            return 10


# ============================
# Daily mode (prod)
# ============================

def _next_day(d: datetime.date) -> datetime.date:
    return d + datetime.timedelta(days=1)

def _default_send_at_for_day(day: datetime.date) -> timezone.datetime:
    hour = int(getattr(settings, "SEND_HOUR_LOCAL", 9))
    return timezone.make_aware(
        datetime.datetime.combine(day, datetime.time(hour=hour, minute=0, second=0)),
        timezone.get_current_timezone(),
    )

def _global_day_has_batch(day: datetime.date) -> bool:
    return EmailBatch.objects.filter(stage_code=BATCH_STAGE_CODE, scheduled_for=day).exists()

def _next_global_free_day_without_batch(start_day: datetime.date) -> datetime.date:
    day = start_day
    for _ in range(366):
        if not _global_day_has_batch(day):
            return day
        day = _next_day(day)
    return _next_day(start_day)


# ============================
# Slot mode (test)
# ============================

def _slot_bounds(send_at_dt: timezone.datetime) -> Tuple[timezone.datetime, timezone.datetime]:
    """Return [start, end) bounds for the slot starting at send_at_dt."""
    assert FAST_TEST_MINUTES and FAST_TEST_MINUTES > 0
    start = send_at_dt
    end = start + datetime.timedelta(minutes=FAST_TEST_MINUTES)
    return start, end

def _global_slot_has_batch(send_at_dt: timezone.datetime) -> bool:
    """True if a batch exists whose send_at falls within this slot window."""
    start, end = _slot_bounds(send_at_dt)
    return EmailBatch.objects.filter(
        stage_code=BATCH_STAGE_CODE,
        send_at__gte=start,
        send_at__lt=end,
    ).exists()

def _next_global_free_slot(start_dt: timezone.datetime) -> timezone.datetime:
    """Find the next send_at_dt (rounded to slot size) with no batch."""
    assert FAST_TEST_MINUTES and FAST_TEST_MINUTES > 0
    # snap start to nearest slot boundary (optional simple approach: use start_dt as-is)
    send_at_dt = start_dt
    for _ in range(24 * 60):  # up to a day worth of slots
        if not _global_slot_has_batch(send_at_dt):
            return send_at_dt
        send_at_dt = send_at_dt + datetime.timedelta(minutes=FAST_TEST_MINUTES)
    # fallback: one more slot
    return start_dt + datetime.timedelta(minutes=FAST_TEST_MINUTES)


# ============================
# Advisory locks (for both)
# ============================

def _advisory_lock_key(key: str) -> None:
    try:
        with connection.cursor() as cur:
            cur.execute("SELECT pg_advisory_lock(hashtext(%s))", [key])
    except Exception:
        pass

def _advisory_unlock_key(key: str) -> None:
    try:
        with connection.cursor() as cur:
            cur.execute("SELECT pg_advisory_unlock(hashtext(%s))", [key])
    except Exception:
        pass


# ============================
# Batch creators (global)
# ============================

def _get_or_create_global_batch_daily(
    day: datetime.date, *, send_at_dt: timezone.datetime, pipeline_id: str
) -> EmailBatch:
    key = f"email_batch:day:{day.isoformat()}"
    existing = (
        EmailBatch.objects.filter(stage_code=BATCH_STAGE_CODE, scheduled_for=day)
        .order_by("created_at").first()
    )
    if existing:
        if existing.send_at != send_at_dt:
            existing.send_at = send_at_dt
            existing.save(update_fields=["send_at", "updated_at"])
        return existing

    _advisory_lock_key(key)
    try:
        with transaction.atomic():
            existing = (
                EmailBatch.objects.select_for_update()
                .filter(stage_code=BATCH_STAGE_CODE, scheduled_for=day)
                .order_by("created_at").first()
            )
            if existing:
                if existing.send_at != send_at_dt:
                    existing.send_at = send_at_dt
                    existing.save(update_fields=["send_at", "updated_at"])
                return existing

            pipeline = Pipeline.objects.get(id=pipeline_id)
            sg_batch_id = create_batch_id()
            return EmailBatch.objects.create(
                pipeline=pipeline,
                stage_code=BATCH_STAGE_CODE,
                scheduled_for=day,
                send_at=send_at_dt,
                sendgrid_batch_id=sg_batch_id,
                planned_count=0,
                queued_count=0,
                processed_count=0,
                delivered_count=0,
                bounced_count=0,
                status="planned",
            )
    finally:
        _advisory_unlock_key(key)


def _get_or_create_global_batch_slot(
    send_at_dt: timezone.datetime, *, pipeline_id: str
) -> EmailBatch:
    """One batch per slot window [send_at, send_at+FAST_TEST_MINUTES)."""
    assert FAST_TEST_MINUTES and FAST_TEST_MINUTES > 0
    start, end = _slot_bounds(send_at_dt)
    key = f"email_batch:slot:{start.isoformat()}"

    existing = (
        EmailBatch.objects.filter(
            stage_code=BATCH_STAGE_CODE,
            send_at__gte=start,
            send_at__lt=end,
        ).order_by("created_at").first()
    )
    if existing:
        return existing

    _advisory_lock_key(key)
    try:
        with transaction.atomic():
            existing = (
                EmailBatch.objects.select_for_update()
                .filter(
                    stage_code=BATCH_STAGE_CODE,
                    send_at__gte=start,
                    send_at__lt=end,
                ).order_by("created_at").first()
            )
            if existing:
                return existing

            pipeline = Pipeline.objects.get(id=pipeline_id)
            sg_batch_id = create_batch_id()
            # scheduled_for stays as date for UI/filters; uniqueness is by slot via send_at window
            return EmailBatch.objects.create(
                pipeline=pipeline,
                stage_code=BATCH_STAGE_CODE,
                scheduled_for=send_at_dt.date(),
                send_at=send_at_dt,
                sendgrid_batch_id=sg_batch_id,
                planned_count=0,
                queued_count=0,
                processed_count=0,
                delivered_count=0,
                bounced_count=0,
                status="planned",
            )
    finally:
        _advisory_unlock_key(key)


# ============================
# Attach (enforce quota)
# ============================

def _assign_items_to_batch_only(items: List[PipelineItem], batch: EmailBatch) -> int:
    """
    Attach items to the batch; DO NOT send or move stage here.
    Hard-cap by quota so planned_count never exceeds quota.
    """
    if not items:
        return 0

    already = int(batch.planned_count or 0)
    quota = int(get_daily_quota())
    remaining = max(0, quota - already)
    if remaining <= 0:
        return 0

    slice_items = items[:remaining]
    if not slice_items:
        return 0

    ids = [i.id for i in slice_items]
    PipelineItem.objects.filter(id__in=ids).update(batch=batch)

    attach_n = len(slice_items)
    batch.planned_count = already + attach_n
    batch.save(update_fields=["planned_count", "updated_at"])
    return attach_n


# ============================
# Planner (entry point)
# ============================

def plan_and_schedule_from_validation_now_and_future(
    *, immediate_buffer_seconds: int = 5, pipeline_id: str
) -> int:
    """
    GLOBAL one-batch rule:
      • Daily mode: at most 1 batch per calendar day.
      • Slot mode (test): at most 1 batch per FAST_TEST_MINUTES window.
    Items remain in data_validation until the batch’s send_at; the Celery task will send
    immediately via SendGrid, move items to email_outreach/queued, and webhooks finish.
    """
    quota = get_daily_quota()

    # Pull THIS pipeline's unscheduled items in data_validation
    # unscheduled = list(
    #     PipelineItem.objects
    #     .select_related("company", "current_stage", "current_stage__template")
    #     .filter(
    #         pipeline_id=pipeline_id,
    #         scheduled_for__isnull=True,
    #         current_stage__template__code=STAGE_CODE_VALIDATION,
    #         company__is_validated=True
    #     )
    #     .order_by("created_at")
    # )
    unscheduled = list(
    PipelineItem.objects
    .select_related("current_stage__template")  # Keep for filtering
    .only(
        'id',                # Only field actually used
        'current_stage_id',  # FK for select_related
    )
    .filter(
        pipeline_id=pipeline_id,
        scheduled_for__isnull=True,
        current_stage__template__code=STAGE_CODE_VALIDATION,
        company__is_validated=True
    )
    .order_by("created_at")
)
    if not unscheduled:
        return 0

    total_attached = 0

    if not FAST_TEST_MINUTES:
        # ------- DAILY MODE -------
        today = timezone.localdate()
        anchor_day = today

        while unscheduled:
            free_day = _next_global_free_day_without_batch(anchor_day)
            send_at_dt = (
                timezone.now() + datetime.timedelta(seconds=max(0, immediate_buffer_seconds))
                if free_day == today else _default_send_at_for_day(free_day)
            )

            batch_before = (
                EmailBatch.objects.filter(stage_code=BATCH_STAGE_CODE, scheduled_for=free_day).only("id").first()
            )
            batch = _get_or_create_global_batch_daily(free_day, send_at_dt=send_at_dt, pipeline_id=pipeline_id)

            proposed = unscheduled[:quota]
            with transaction.atomic():
                if proposed:
                    PipelineItem.objects.filter(id__in=[i.id for i in proposed]).update(scheduled_for=free_day)

            attached = _assign_items_to_batch_only(proposed, batch)
            if attached == 0:
                anchor_day = free_day + datetime.timedelta(days=1)
                continue

            total_attached += attached
            unscheduled = unscheduled[attached:]

            if batch_before is None:
                send_batch_task.apply_async(args=[str(batch.id)], eta=send_at_dt)

            anchor_day = free_day + datetime.timedelta(days=1)

            if not unscheduled:
                break

        return total_attached

    else:
        # ------- SLOT MODE (TEST) -------
        slot_minutes = int(FAST_TEST_MINUTES)
        now = timezone.now()
        # First slot starts after a tiny buffer so you can observe easily
        anchor_send_at = now + datetime.timedelta(seconds=max(0, immediate_buffer_seconds))

        while unscheduled:
            free_send_at = _next_global_free_slot(anchor_send_at)

            # For UI/filters, we still set scheduled_for as the DATE of the slot
            scheduled_for_day = free_send_at.date()

            batch_before = (
                EmailBatch.objects.filter(
                    stage_code=BATCH_STAGE_CODE,
                    send_at__gte=free_send_at,
                    send_at__lt=free_send_at + datetime.timedelta(minutes=slot_minutes),
                ).only("id").first()
            )
            batch = _get_or_create_global_batch_slot(free_send_at, pipeline_id=pipeline_id)

            proposed = unscheduled[:quota]
            with transaction.atomic():
                if proposed:
                    PipelineItem.objects.filter(id__in=[i.id for i in proposed]).update(scheduled_for=scheduled_for_day)

            attached = _assign_items_to_batch_only(proposed, batch)
            if attached == 0:
                # no capacity in this slot (shouldn't happen right after creation)
                anchor_send_at = free_send_at + datetime.timedelta(minutes=slot_minutes)
                continue

            total_attached += attached
            unscheduled = unscheduled[attached:]

            if batch_before is None:
                send_batch_task.apply_async(args=[str(batch.id)], eta=free_send_at)

            # advance to the next slot after this one
            anchor_send_at = free_send_at + datetime.timedelta(minutes=slot_minutes)

            if not unscheduled:
                break

        return total_attached
