# company_pipeline/tasks.py
from __future__ import annotations

import base64
from typing import List, Optional

from celery import shared_task
from django.conf import settings
from django.db import transaction

from company_pipeline.models import PipelineItem
from company_pipeline.models.quota import EmailBatch, GlobalConfig
from company_pipeline.utils.email import build_email_outreach
from company_pipeline.integrations.sendgrid import schedule_single
from company_pipeline.utils.ai_calling import get_or_create_ai_call_link, build_tracking_absolute


@shared_task(bind=True, autoretry_for=(Exception,), retry_backoff=True, max_retries=5)
def plan_and_schedule_from_validation_task(self, immediate_buffer_seconds: int = 5, pipeline_id: Optional[str] = None):
    """
    Keep your original entrypoint, but it will now schedule Celery tasks (ETA) for future days
    instead of asking SendGrid to schedule ahead.
    """
    from ..scheduling import plan_and_schedule_from_validation_now_and_future
    return plan_and_schedule_from_validation_now_and_future(
        immediate_buffer_seconds=immediate_buffer_seconds,
        pipeline_id=pipeline_id,
    )


@shared_task(bind=True, autoretry_for=(Exception,), retry_backoff=True, max_retries=5)
def send_batch_task(self, batch_id: str):
    """
    Runs at the batch's send time. Sends ALL emails in this EmailBatch immediately via SendGrid
    (no SendGrid future scheduling), sets sg_message_id, and moves items → email_outreach/queued.
    Idempotent: only one worker will 'claim' a PLANNED batch.
    """
    # 1) Claim the batch atomically to avoid dup sends on retries/multiple workers.
    with transaction.atomic():
        # SELECT ... FOR UPDATE would also work, but a status guard keeps it simple & robust.
        updated = EmailBatch.objects.filter(pk=batch_id, status="planned").update(status="queued")
        if updated == 0:
            # Already claimed/sent/processing — nothing to do.
            return 0
        batch = EmailBatch.objects.select_for_update().get(pk=batch_id)

    # 2) Load items for this batch
    items = list(
        PipelineItem.objects
        .select_related("company", "current_stage", "current_stage__template")
        .filter(batch=batch)
        .order_by("created_at")
    )
    if not items:
        # Nothing to send; mark completed quickly.
        with transaction.atomic():
            EmailBatch.objects.filter(pk=batch_id).update(status="completed")
        return 0

    gc = GlobalConfig.objects.first()
    global_attachment = gc.email_outreach_attachment if gc and gc.email_outreach_attachment else None

    sg_attachment = None
    investor_deck_url = ""
    if global_attachment:
        content_bytes = global_attachment.read()
        sg_attachment = {
            "content": base64.b64encode(content_bytes).decode("utf-8"),
            "type": "application/octet-stream",  # or "application/pdf" if you know it
            "filename": global_attachment.name.split("/")[-1],
            "disposition": "attachment",
        }
        investor_deck_url = getattr(global_attachment, "url", "") or ""


    # 3) Send all items immediately (no send_at to SendGrid)
    queued = 0
    for it in items:
        # Build one-time call link (tracked)
        link = get_or_create_ai_call_link(it)
        tracking_url = build_tracking_absolute(link)

        cfg_local = (it.current_stage.config or {}).copy() if it.current_stage else {}
        cfg_local["call_link_base"] = tracking_url
        cfg_local["call_link_qs"] = {}

        cfg_local["investor_deck_url"] = investor_deck_url


        subject, html, text = build_email_outreach(it.company, cfg_local)

        # IMPORTANT: send immediately (send_at_unix=None)
        sg_message_id = schedule_single(
            to_email=it.company.email,
            from_email=settings.SENDGRID_FROM_EMAIL,
            subject=subject,
            html=html,
            text=text,
            batch_id=batch.sendgrid_batch_id,
            send_at_unix=None,  # ← send now
            custom_args={
                "pipeline_item_id": str(it.id),
                "batch_id": batch.sendgrid_batch_id,
                "stage_code": "email_outreach",
            },
            attachments=[sg_attachment] if sg_attachment else None,  # <<< NEW

        )

        # persist message id + keep batch association (already set)
        updates = {"sg_message_id": sg_message_id} if sg_message_id else {}
        if updates:
            PipelineItem.objects.filter(pk=it.pk).update(**updates)

        # NOW we move the item into email_outreach/queued (only at actual send time)
        try:
            it.transition_to_codes(
                to_stage_code="email_outreach",
                to_step_code="queued",
                note="Queued via internal scheduler (Celery).",
            )
        except Exception:
            # don't block the whole batch on a single item transition
            pass

        queued += 1

    # 4) Update optimistic counters; webhook will reconcile later
    with transaction.atomic():
        b = EmailBatch.objects.select_for_update().get(pk=batch_id)
        b.queued_count = (b.queued_count or 0) + queued
        b.planned_count = max(b.planned_count or 0, queued)
        # Move to 'processing' once sends have been handed to SG (events will complete it)
        if queued > 0:
            b.status = "processing"
        b.save(update_fields=["queued_count", "planned_count", "status", "updated_at"])

    return queued
