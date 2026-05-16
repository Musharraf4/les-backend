from asgiref.sync import async_to_sync
from channels.layers import get_channel_layer
import json

from .serializers import PipelineItemSerializer

HUMAN_REVIEW_STAGE_CODE = "human_review"


def notify_pipeline_item_stage_change(item, *, event_type: str, previous_stage_id=None):
    """
    Send a websocket event to all connected clients (global stream).

    - Includes full nested PipelineItemSerializer (company, stage, step, score).
    - Skips events where the *current* stage is human_review.
    - Ensures the payload is fully JSON-serializable (UUID -> str, etc.).
    """
    channel_layer = get_channel_layer()
    if channel_layer is None:
        return

    # Skip if the new stage is human_review
    current_stage = getattr(item, "current_stage", None)
    current_stage_code = getattr(getattr(current_stage, "template", None), "code", None)
    if current_stage_code == HUMAN_REVIEW_STAGE_CODE:
        return
    current_stage_code = None
    previous_stage_code = None

    if item.current_stage and getattr(item.current_stage, "template", None):
        current_stage_code = item.current_stage.template.code

    if previous_stage_id:
        from company_pipeline.models import PipelineStage
        try:
            prev_stage = PipelineStage.objects.select_related("template").get(id=previous_stage_id)
            previous_stage_code = prev_stage.template.code if prev_stage.template else None
        except PipelineStage.DoesNotExist:
            previous_stage_code = None

    raw_payload = {
        "type": event_type,
        "pipeline_id": str(item.pipeline_id),
        "item_id": str(item.id),
        "current_stage_code": current_stage_code,
        "previous_stage_code": previous_stage_code,
        "item": PipelineItemSerializer(item).data,

    }

    # Make payload safe for channels_redis/msgpack
    safe_payload = json.loads(json.dumps(raw_payload, default=str))

    async_to_sync(channel_layer.group_send)(
        "pipeline_items_global",
        {
            "type": "pipeline_item_event",
            "payload": safe_payload,
        },
    )


def notify_pipeline_item_score_update(score):
    """
    Send websocket event after a CompanyCallScore is updated (e.g. PDF ready).
    Same payload shape as notify_pipeline_item_stage_change, but with a
    different 'type' so frontend can distinguish the event.
    """
    channel_layer = get_channel_layer()
    if channel_layer is None:
        return

    item = score.pipeline_item

    if getattr(item, "is_archived", False):
        return

    current_stage_code = None

    current_stage = getattr(item, "current_stage", None)
    if current_stage and getattr(current_stage, "template", None):
        current_stage_code = current_stage.template.code

    raw_payload = {
        "type": "score_pdf_ready",          # <— event type for frontend
        "pipeline_id": str(item.pipeline_id),
        "item_id": str(item.id),
        "current_stage_code": "ai_analysis",
        "previous_stage_code": current_stage_code,
        "item": PipelineItemSerializer(item).data,
    }

    safe_payload = json.loads(json.dumps(raw_payload, default=str))

    async_to_sync(channel_layer.group_send)(
        "pipeline_items_global",
        {
            "type": "pipeline_item_event",  # same consumer handler as stage changes
            "payload": safe_payload,
        },
    )