# company_pipeline/apis/vapi_webhook.py
from __future__ import annotations

import json
import logging
from typing import Any, Dict, Optional

from django.db import IntegrityError, transaction
from django.utils import timezone

from rest_framework import permissions, status
from rest_framework.response import Response
from rest_framework.views import APIView

from drf_yasg import openapi
from drf_yasg.utils import swagger_auto_schema

from company_pipeline.models.ai_calling import AiCallSession, AiCallLink
from company_pipeline.tasks.ai_call_scoring import score_company_call_session_task
from company_pipeline.serializers.ai_calling import OkResponse

log = logging.getLogger(__name__)


def _dig(d: Any, *keys: Any, default: Any = None) -> Any:
    """Safer nested get: _dig(d, 'a','b','c', default=None)."""
    cur = d
    for k in keys:
        if not isinstance(cur, dict):
            return default
        cur = cur.get(k)
        if cur is None:
            return default
    return cur


class VapiWebhookApi(APIView):
    """
    Unified Vapi → Backend webhook.

    Handles both:
      • Vapi "message"-enveloped events (message.type/status, call.id, message.metadata)
      • Flat event types (type / event / id) if ever sent

    Auto-creates AiCallSession if metadata contains (sessionId + linkToken) and
    the session record does not exist yet.
    """
    permission_classes = [permissions.AllowAny]

    # -------- Swagger --------
    _payload_schema = openapi.Schema(
        type=openapi.TYPE_OBJECT,
        description=(
            "Vapi event payload. Prefer metadata.sessionId (or session_id) for correlation. "
            "Also include metadata.linkToken so the backend can auto-create the session "
            "if the frontend attach hasn't happened yet."
        ),
        properties={
            "type": openapi.Schema(type=openapi.TYPE_STRING),
            "event": openapi.Schema(type=openapi.TYPE_STRING),
            "id": openapi.Schema(type=openapi.TYPE_STRING),
            "call": openapi.Schema(
                type=openapi.TYPE_OBJECT,
                properties={
                    "id": openapi.Schema(type=openapi.TYPE_STRING),
                },
            ),
            "message": openapi.Schema(
                type=openapi.TYPE_OBJECT,
                properties={
                    "type": openapi.Schema(type=openapi.TYPE_STRING),
                    "status": openapi.Schema(type=openapi.TYPE_STRING),
                    "transcriptType": openapi.Schema(type=openapi.TYPE_STRING),
                    "transcript": openapi.Schema(type=openapi.TYPE_STRING),
                    "text": openapi.Schema(type=openapi.TYPE_STRING),
                    "metadata": openapi.Schema(
                        type=openapi.TYPE_OBJECT,
                        properties={
                            "sessionId": openapi.Schema(type=openapi.TYPE_STRING),
                            "session_id": openapi.Schema(type=openapi.TYPE_STRING),
                            "linkToken": openapi.Schema(type=openapi.TYPE_STRING),
                            "link_token": openapi.Schema(type=openapi.TYPE_STRING),
                        },
                    ),
                },
            ),
            "metadata": openapi.Schema(
                type=openapi.TYPE_OBJECT,
                properties={
                    "sessionId": openapi.Schema(type=openapi.TYPE_STRING),
                    "session_id": openapi.Schema(type=openapi.TYPE_STRING),
                    "linkToken": openapi.Schema(type=openapi.TYPE_STRING),
                    "link_token": openapi.Schema(type=openapi.TYPE_STRING),
                },
            ),
        },
    )

    @swagger_auto_schema(
        operation_summary="Vapi webhook (auto-attaches/creates session if needed)",
        request_body=_payload_schema,
        responses={200: OkResponse, 400: "Bad Request"},
        tags=["AI Calling", "Webhooks"],
    )
    def post(self, request):
        # If you add HMAC verification later, verify signature here before parsing.
        try:
            body: Dict[str, Any] = request.data if isinstance(request.data, dict) \
                else json.loads(request.body.decode("utf-8"))
        except Exception:
            return Response({"ok": False, "error": "invalid json"}, status=status.HTTP_400_BAD_REQUEST)

        # ---- Envelope ----
        message: Dict[str, Any] = body.get("message") or {}

        # call can be top-level OR under message.call
        call_obj: Dict[str, Any] = body.get("call") or _dig(message, "call") or {}

        # prefer top-level metadata, then message.metadata, else assistantOverrides metadata
        metadata: Dict[str, Any] = (
            body.get("metadata")
            or message.get("metadata")
            or _dig(message, "call", "assistantOverrides", "metadata")
            or _dig(message, "assistant", "assistantOverrides", "metadata")
            or {}
        )

        # ---- Event typing ----
        event_flat = body.get("type") or body.get("event")
        msg_type = message.get("type")
        status_in_msg = message.get("status")
        transcript_type = message.get("transcriptType")

        # ---- Identifiers ----
        call_id = (
            _dig(call_obj, "id")
            or body.get("call_id")
            or body.get("callId")
            or message.get("callId")
            or _dig(message, "call", "id")
            or body.get("id")
        )

        sid = metadata.get("session_id") or metadata.get("sessionId")
        link_token = metadata.get("link_token") or metadata.get("linkToken")

        # ---- Debug prints (keep while integrating) ----
        print("========== Incoming Webhook Debug ==========")
        print(f"[Webhook] {request.method} {request.get_full_path()} Host={request.get_host()}")
        print(f"Event Type (flat): {event_flat}")
        print(f"Message Type: {msg_type}")
        print(f"Message Status: {status_in_msg}")
        print(f"Transcript Type: {transcript_type}")
        print(f"Call ID: {call_id}")
        print(f"Session ID (sid): {sid}")
        print(f"Link Token: {link_token}")
        print("------ Message Object ------")
        print(message)
        print("------ Call Object ------")
        print(call_obj)
        print("------ Metadata ------")
        print(metadata)
        print("============================================\n")

        # ---- Resolve (or auto-create) session ----
        sess = self._resolve_or_create_session(
            sid=sid, link_token=link_token, call_id=call_id, first_payload=body
        )

        # If we still can't correlate, don't 404 (would cause provider retries)
        if not sess:
            log.warning(
                "Vapi webhook: cannot correlate yet (sid=%s, call_id=%s, link_token_present=%s)",
                sid, call_id, bool(link_token),
            )
            return Response({"ok": True, "note": "no session yet"}, status=status.HTTP_200_OK)

        item = sess.pipeline_item
        if item is None:
            # Rare misconfiguration; 200 to avoid retries but signal in note
            log.error("Vapi webhook: session %s has no pipeline_item", sess.id)
            return Response({"ok": True, "note": "pipeline item missing on session"}, status=status.HTTP_200_OK)

        # ---- Normalize event name to internal ----
        normalized = self._normalize_event(
            msg_type=msg_type,
            status_in_msg=status_in_msg,
            event_flat=event_flat,
            transcript_type=transcript_type,
        )

        # ---- Handle events ----
        if normalized == "call.started":
            self._handle_call_started(sess, body)
            self._safe_transition(
                item,
                to_stage_code="ai_call_initiated",
                to_step_code="in_progress",
                note="Vapi: call.started",
            )
            return Response({"ok": True})

        if normalized in ("transcript.chunk", "transcript.final"):
            log.exception("Normalized is ", normalized)
            text = message.get("transcript") or message.get("text") or body.get("text") or ""
            if text:
                try:
                    sess.append_transcript(text, json_piece=body)
                except Exception:
                    log.exception("append_transcript failed for session %s", sess.id)
            # Keep in progress
            self._safe_transition(
                item,
                to_stage_code="ai_call_initiated",
                to_step_code="in_progress",
                note=f"Vapi: {normalized}",
            )

            return Response({"ok": True})

        if normalized == "call.ended":
            self._handle_call_ended(sess, body)
            self._safe_transition(
                item,
                to_stage_code="ai_call_initiated",
                to_step_code="ended",
                note="Vapi: call.ended",
            )
            self._maybe_auto_advance(item)
            if msg_type == 'end-of-call-report':
                    try:
                        score_company_call_session_task.delay(str(sess.id))
                    except Exception:
                        log.exception("Failed to enqueue score_company_call_session_task for %s", sess.id)

            return Response({"ok": True})

        # Unknown/benign → OK
        return Response({"ok": True, "note": f"ignored: {msg_type or event_flat}"})

    # =========================
    # Helpers
    # =========================

    def _resolve_or_create_session(
        self,
        *,
        sid: Optional[str],
        link_token: Optional[str],
        call_id: Optional[str],
        first_payload: Dict[str, Any],
    ) -> Optional[AiCallSession]:
        """
        1) Try by session id.
        2) Try by call_id.
        3) If still missing & we have sid + link_token → auto-create.
        """
        sess: Optional[AiCallSession] = None

        if sid:
            sess = (
                AiCallSession.objects
                .filter(id=sid)
                .select_related(
                    "pipeline_item",
                    "pipeline_item__current_stage",
                    "pipeline_item__current_stage__template",
                )
                .first()
            )
            if sess and call_id and not sess.vapi_call_id:
                sess.vapi_call_id = call_id
                sess.save(update_fields=["vapi_call_id", "updated_at"])

        if not sess and call_id:
            sess = (
                AiCallSession.objects
                .filter(vapi_call_id=call_id)
                .select_related(
                    "pipeline_item",
                    "pipeline_item__current_stage",
                    "pipeline_item__current_stage__template",
                )
                .first()
            )

        # Auto-create if we can correlate via link_token + sid
        if not sess and sid and link_token:
            link = (
                AiCallLink.objects
                .select_related("pipeline_item", "company")
                .filter(token=link_token)
                .first()
            )
            if not link:
                log.warning(
                    "Webhook auto-create skipped: link_token=%s not found (sid=%s)",
                    link_token, sid,
                )
                return None

            try:
                with transaction.atomic():
                    sess = AiCallSession.objects.create(
                        id=sid,
                        link=link,
                        pipeline_item=link.pipeline_item,
                        company=link.company,
                        vapi_call_id=call_id,
                        status="initiated",
                        started_at=None,
                        meta={
                            "created_via": "webhook_auto",
                            "first_payload": first_payload,
                        },
                    )
                    log.info(
                        "Webhook auto-created session id=%s for link=%s",
                        sid, link.id,
                    )
            except IntegrityError:
                # Race: session created concurrently; read it back
                sess = AiCallSession.objects.filter(id=sid).first()

        return sess

    @staticmethod
    def _normalize_event(
        *,
        msg_type: Optional[str],
        status_in_msg: Optional[str],
        event_flat: Optional[str],
        transcript_type: Optional[str],
    ) -> str:
        """
        Map provider-specific shapes to a compact internal lifecycle.
        """
        if msg_type == "status-update":
            if status_in_msg == "in-progress":
                return "call.started"
            if status_in_msg == "ended":
                return "call.ended"
            if status_in_msg in ("queued", "ringing"):
                return "call.queued"

        if msg_type == "transcript":
            # Treat any transcript as a chunk unless explicitly final
            if (transcript_type or "").lower() == "final":
                return "transcript.final"
            return "transcript.chunk"

        if msg_type in ("hang", "end-of-call-report"):
            return "call.ended"

        # Fall back to flat
        return event_flat or "unknown"

    @staticmethod
    def _handle_call_started(sess: AiCallSession, body: Dict[str, Any]) -> None:
        sess.status = "started"
        if not sess.started_at:
            sess.started_at = timezone.now()

        meta = sess.meta or {}
        meta.setdefault("webhook_started", body)
        sess.meta = meta

        # Ensure vapi_call_id captured if available in late events
        call_id = (
            _dig(body, "call", "id")
            or _dig(body, "message", "call", "id")
            or body.get("call_id")
            or body.get("callId")
            or _dig(body, "message", "callId")
            or body.get("id")
        )
        if call_id and not sess.vapi_call_id:
            sess.vapi_call_id = call_id

        sess.save(update_fields=["vapi_call_id", "status", "started_at", "meta", "updated_at"])

    @staticmethod
    def _handle_call_ended(sess: AiCallSession, body: Dict[str, Any]) -> None:
        sess.status = "ended"
        sess.ended_at = timezone.now()

        meta = sess.meta or {}
        meta.setdefault("webhook_ended", body)
        sess.meta = meta

        # As above, capture call_id if it was missing earlier
        call_id = (
            _dig(body, "call", "id")
            or _dig(body, "message", "call", "id")
            or body.get("call_id")
            or body.get("callId")
            or _dig(body, "message", "callId")
            or body.get("id")
        )
        if call_id and not sess.vapi_call_id:
            sess.vapi_call_id = call_id

        sess.save(update_fields=["vapi_call_id", "status", "ended_at", "meta", "updated_at"])

    @staticmethod
    def _safe_transition(item, *, to_stage_code: str, to_step_code: Optional[str] = None, note: str = "") -> None:
        try:
            kwargs = {"to_stage_code": to_stage_code, "note": note}
            if to_step_code:
                kwargs["to_step_code"] = to_step_code
            item.transition_to_codes(**kwargs)
        except Exception:
            log.exception(
                "Stage transition failed for item %s → %s/%s",
                getattr(item, "id", None), to_stage_code, to_step_code
            )

    @staticmethod
    def _maybe_auto_advance(item) -> None:
        """
        If the current stage template defines a 'next_code', automatically advance.
        """
        try:
            cur_tpl = item.current_stage.template if item.current_stage else None
            next_code = getattr(cur_tpl, "next_code", None)
            if cur_tpl and cur_tpl.code == "ai_call_initiated" and next_code:
                item.transition_to_codes(to_stage_code=next_code, note="Auto via Vapi: call.ended")
        except Exception:
            log.exception(
                "Auto-advance failed for item %s after call.ended",
                getattr(item, "id", None)
            )
