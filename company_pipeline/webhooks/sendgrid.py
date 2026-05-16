# company_pipeline/webhooks/sendgrid.py
from __future__ import annotations
import logging
import uuid
from typing import Any, Dict, List, Optional

from django.utils import timezone
from django.db import transaction
from rest_framework.views import APIView
from rest_framework.response import Response
from rest_framework.permissions import AllowAny

from company_pipeline.models import PipelineItem
from company_pipeline.models.quota import EmailBatch  # adjust import path if needed

log = logging.getLogger(__name__)

# Map SG events → step codes in email_outreach
EVENT_TO_STEP = {
    "processed": "processed",
    "delivered": "delivered",
    "bounce": "bounced",   # SG posts "bounce"
    "bounced": "bounced",  # just in case
    # Optionally extend:
    # "dropped": "bounced",
    # "deferred": "processed",
}

# Step ordering inside email_outreach: only move "forward" (prevent downgrades)
STEP_RANK = {
    "processed": 1,
    "delivered": 2,
    "bounced":  2,  # terminal like delivered for our purposes
}


class SendGridEventsView(APIView):
    permission_classes = [AllowAny]

    # -------------------------
    # Resolution helpers (yours)
    # -------------------------
    def _find_item(
        self,
        *,
        item_id: Optional[str],
        sg_mid: Optional[str],
        batch: Optional[EmailBatch],
        email: Optional[str],
        stage_code: Optional[str],
    ):
        """
        Try to resolve the PipelineItem via:
        1) pipeline_item_id (custom_arg)
        2) sg_message_id
        3) (batch + recipient email)
        4) (scheduled_for day + stage_code + email)
        """
        # 1) by UUID (best)
        if item_id:
            try:
                pk = uuid.UUID(str(item_id))
                return (
                    PipelineItem.objects
                    .select_related("current_stage", "current_stage__template", "pipeline", "company")
                    .get(id=pk)
                )
            except (ValueError, PipelineItem.DoesNotExist):
                pass

        # 2) by sg_message_id
        if sg_mid:
            try:
                return (
                    PipelineItem.objects
                    .select_related("current_stage", "current_stage__template", "pipeline", "company")
                    .get(sg_message_id=sg_mid)
                )
            except PipelineItem.DoesNotExist:
                pass

        # 3) by (batch + recipient email)
        if batch and email:
            try:
                return (
                    PipelineItem.objects
                    .select_related("current_stage", "current_stage__template", "pipeline", "company")
                    .get(batch=batch, company__email=email)
                )
            except PipelineItem.DoesNotExist:
                pass

        # 4) by (scheduled_for day + stage_code + email) – last resort
        if email and stage_code and batch:
            try:
                return (
                    PipelineItem.objects
                    .select_related("current_stage", "current_stage__template", "pipeline", "company")
                    .get(
                        scheduled_for=batch.scheduled_for,
                        current_stage__template__code=stage_code,
                        company__email=email,
                    )
                )
            except PipelineItem.DoesNotExist:
                pass

        return None

    def _recompute_batch_counters(self, batch_pk):
        with transaction.atomic():
            b = EmailBatch.objects.select_for_update().get(pk=batch_pk)
            # derive from DB truth
            statuses = list(b.items.values_list("current_step__template__code", flat=True))
            planned   = len(statuses)
            queued    = sum(s in ("queued", "processed", "delivered", "bounced") for s in statuses)
            processed = sum(s == "processed" for s in statuses)
            delivered = sum(s == "delivered" for s in statuses)
            bounced   = sum(s == "bounced" for s in statuses)

            b.planned_count   = planned
            b.queued_count    = queued
            b.processed_count = processed
            b.delivered_count = delivered
            b.bounced_count   = bounced

            if queued > 0 and (delivered + bounced) >= queued:
                b.status = "completed"
            elif processed > 0 or delivered > 0:
                b.status = "processing"

            b.save(update_fields=[
                "planned_count", "queued_count", "processed_count",
                "delivered_count", "bounced_count", "status", "updated_at"
            ])

    # -------------------------
    # New helpers to block downgrades
    # -------------------------
    def _get_current_email_outreach_step(self, item: PipelineItem) -> Optional[str]:
        """
        Return current step code if the item is already in email_outreach/*, else None.
        """
        try:
            stg = item.current_stage
            if stg and stg.template and stg.template.code == "email_outreach":
                step = item.current_step
                if step and step.template:
                    return step.template.code
        except Exception:
            pass
        return None

    def _can_advance(self, current_step_code: Optional[str], new_step_code: str) -> bool:
        """Prevent downgrades; allow None → anything, and forward moves only."""
        if current_step_code is None:
            return True
        return STEP_RANK.get(new_step_code, 0) >= STEP_RANK.get(current_step_code, 0)

    # -------------------------
    # Webhook
    # -------------------------
    @transaction.atomic
    def post(self, request, *args, **kwargs):
        raw_events = request.data if isinstance(request.data, list) else [request.data]

        # Normalize + sort by (sg_message_id, timestamp ASC)
        # Ensures 'processed' (earlier) is handled before 'delivered' for same message
        def _norm(ev: Dict[str, Any]) -> Dict[str, Any]:
            ev = dict(ev or {})
            ev["event"] = (ev.get("event") or "").lower()
            # prefer explicit sg_message_id; fallback to smtp-id
            ev["sg_message_id"] = ev.get("sg_message_id") or ev.get("smtp-id")
            try:
                ev["timestamp"] = int(ev.get("timestamp") or 0)
            except Exception:
                ev["timestamp"] = 0
            return ev

        events: List[Dict[str, Any]] = [_norm(e) for e in raw_events]
        events.sort(key=lambda e: (e.get("sg_message_id") or "", e["timestamp"]))

        touched_batches = set()

        for ev in events:
            try:
                event = ev["event"]
                step_code = EVENT_TO_STEP.get(event)
                if not step_code:
                    continue

                # read both top-level and custom_args
                custom_args = ev.get("custom_args") or {}
                reason = custom_args.get("reason") or ev.get("reason")  # <-- NEW

                batch_token = custom_args.get("batch_id") or ev.get("batch_id") or ev.get("sg_event_id")
                item_id     = custom_args.get("pipeline_item_id") or ev.get("pipeline_item_id")
                sg_mid      = ev.get("sg_message_id")
                email       = ev.get("email")
                stage_code  = custom_args.get("stage_code") or ev.get("stage_code") or "email_outreach"

                batch = None
                if batch_token:
                    try:
                        batch = EmailBatch.objects.select_for_update().get(sendgrid_batch_id=batch_token)
                        touched_batches.add(batch.pk)
                    except EmailBatch.DoesNotExist:
                        batch = None

                item = self._find_item(
                    item_id=item_id,
                    sg_mid=sg_mid,
                    batch=batch,
                    email=email,
                    stage_code=stage_code,
                )
                if not item:
                    log.warning("SendGrid webhook: could not match item. Payload: %s", ev)
                    continue

                if reason == "company_score_ready":
                    # We still matched the item, but this is a post-call score email.
                    # Do NOT move the item back to email_outreach/*
                    log.info(
                        "SendGrid webhook: score email event (%s) for item %s; "
                        "skipping pipeline transition.",
                        event,
                        item.id,
                    )
                    # no emailed_at update, no transition_to_codes
                    continue

                # first-time emailed_at on 'processed'
                if step_code == "processed" and not item.emailed_at:
                    PipelineItem.objects.filter(pk=item.pk).update(emailed_at=timezone.now())

                # prevent downgrades
                current_step = self._get_current_email_outreach_step(item)
                if not self._can_advance(current_step, step_code):
                    # ignore downgrades like delivered → processed
                    continue

                # Move to email_outreach/<step_code> (idempotent)
                try:
                    item.transition_to_codes(
                        to_stage_code="email_outreach",
                        to_step_code=step_code,
                        note=f"SendGrid webhook: {event}",
                    )
                except Exception:
                    log.exception("Failed to mark email_outreach step '%s' for item %s", step_code, item.id)

            except Exception:
                log.exception("SendGrid webhook error on event: %s", ev)

        # reconcile counters from DB truth for any batches we touched
        for pk in touched_batches:
            try:
                self._recompute_batch_counters(pk)
            except EmailBatch.DoesNotExist:
                pass

        return Response({"ok": True})

