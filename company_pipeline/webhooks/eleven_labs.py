# company_pipeline/apis/eleven_webhook.py
from __future__ import annotations

import hmac, time, json, logging
from hashlib import sha256
from typing import Any, Dict, Optional, List

from django.conf import settings
from django.db import IntegrityError, transaction
from django.utils import timezone

from rest_framework import permissions, status
from rest_framework.response import Response
from rest_framework.views import APIView

from drf_yasg import openapi
from drf_yasg.utils import swagger_auto_schema

from company_pipeline.models.ai_calling import AiCallSession, AiCallLink
from company_pipeline.serializers.ai_calling import OkResponse
from company_pipeline.tasks.ai_call_scoring import score_company_call_session_task

log = logging.getLogger(__name__)


def _dig(d: Any, *keys: Any, default: Any = None) -> Any:
    cur = d
    for k in keys:
        if not isinstance(cur, dict):
            return default
        cur = cur.get(k)
        if cur is None:
            return default
    return cur


class ElevenLabsWebhookApi(APIView):
    """
    ElevenLabs post-call webhook handler.

    Handles:
      • Transcription webhooks: type = "post_call_transcription"

    Verifies HMAC using ELEVENLABS_WEBHOOK_SECRET.
    Correlates session via dynamic variables: session_id / link_token, else falls back to conversation_id.
    Saves full speaker-tagged transcript, updates session lifecycle, and advances pipeline stage.
    """
    permission_classes = [permissions.AllowAny]

    # -------- Swagger --------
    # _payload_schema = openapi.Schema(
    #     type=openapi.TYPE_OBJECT,
    #     description="ElevenLabs post-call webhook payload (type=post_call_transcription).",
    #     properties={
    #         "type": openapi.Schema(type=openapi.TYPE_STRING),
    #         "event_timestamp": openapi.Schema(type=openapi.TYPE_INTEGER),
    #         "data": openapi.Schema(
    #             type=openapi.TYPE_OBJECT,
    #             properties={
    #                 "agent_id": openapi.Schema(type=openapi.TYPE_STRING),
    #                 "conversation_id": openapi.Schema(type=openapi.TYPE_STRING),
    #                 "status": openapi.Schema(type=openapi.TYPE_STRING),
    #                 "user_id": openapi.Schema(type=openapi.TYPE_STRING),
    #                 "transcript": openapi.Schema(type=openapi.TYPE_ARRAY, items=openapi.Items(type=openapi.TYPE_OBJECT)),
    #                 "metadata": openapi.Schema(type=openapi.TYPE_OBJECT),
    #                 "analysis": openapi.Schema(type=openapi.TYPE_OBJECT),
    #                 "conversation_initiation_client_data": openapi.Schema(type=openapi.TYPE_OBJECT),
    #             },
    #         ),
    #     },
    # )
    #
    # @swagger_auto_schema(
    #     operation_summary="ElevenLabs post-call webhook",
    #     request_body=_payload_schema,
    #     responses={200: OkResponse, 400: "Bad Request", 401: "Unauthorized"},
    #     tags=["AI Calling", "Webhooks"],
    # )
    def post(self, request):
        # ---- Verify signature (required) ----

        secret = getattr(settings, "ELEVENLABS_WEBHOOK_SECRET", None)
        if not secret:
            log.error("ELEVENLABS_WEBHOOK_SECRET missing in settings")
            return Response({"ok": False, "error": "server_misconfigured"}, status=status.HTTP_500_INTERNAL_SERVER_ERROR)

        # Raw body (bytes) for HMAC
        try:
            raw = request.body  # bytes
        except Exception:
            return Response({"ok": False, "error": "invalid_body"}, status=status.HTTP_400_BAD_REQUEST)

        sig_header = request.headers.get("elevenlabs-signature") or request.headers.get("ElevenLabs-Signature")
        if not sig_header:
            return Response({"ok": False, "error": "missing_signature"}, status=status.HTTP_401_UNAUTHORIZED)

        try:
            # Format: "t=<unix>,v0=<hexdigest>"
            parts = dict(p.split("=", 1) for p in sig_header.split(","))
            ts_str = parts.get("t")
            v0_recv = parts.get("v0")
            if not ts_str or not v0_recv:
                raise ValueError("bad header")
            # 30-minute tolerance
            if int(ts_str) < int(time.time()) - (30 * 60):
                return Response({"ok": False, "error": "stale_signature"}, status=status.HTTP_401_UNAUTHORIZED)
            msg = f"{ts_str}.{raw.decode('utf-8')}".encode("utf-8")
            mac = hmac.new(secret.encode("utf-8"), msg=msg, digestmod=sha256).hexdigest()
            if v0_recv != mac:
                return Response({"ok": False, "error": "bad_signature"}, status=status.HTTP_401_UNAUTHORIZED)
        except Exception:
            return Response({"ok": False, "error": "invalid_signature_header"}, status=status.HTTP_401_UNAUTHORIZED)

        # ---- Parse JSON ----
        try:
            body: Dict[str, Any] = json.loads(raw.decode("utf-8"))
        except Exception:
            return Response({"ok": False, "error": "invalid_json"}, status=status.HTTP_400_BAD_REQUEST)

        event_type = body.get("type")
        data = body.get("data") or {}
        if event_type != "post_call_transcription":
            # Accept benign types
            return Response({"ok": True, "note": f"ignored type: {event_type}"})

        # ---- Pull identifiers & metadata ----
        conversation_id = data.get("conversation_id")
        agent_id = data.get("agent_id")
        status_str = (data.get("status") or "").lower()

        # Dynamic variables from initiation (where we expect session/context)
        dyn_vars = _dig(data, "conversation_initiation_client_data", "dynamic_variables") or {}
        sid = dyn_vars.get("session_id") or dyn_vars.get("sessionId")
        link_token = dyn_vars.get("link_token") or dyn_vars.get("linkToken")

        # ---- Resolve or create session ----
        sess = self._resolve_or_create_session(
            sid=sid,
            link_token=link_token,
            call_id=conversation_id,          # store Eleven conv IDi in vapi_call_id for continuity
            first_payload=body,
        )

        if not sess:
            log.warning("Eleven webhook: cannot correlate (sid=%s, conv_id=%s, link_token?=%s)", sid, conversation_id, bool(link_token))
            return Response({"ok": True, "note": "no session yet"})

        item = sess.pipeline_item
        if item is None:
            log.error("Eleven webhook: session %s has no pipeline_item", sess.id)
            return Response({"ok": True, "note": "pipeline item missing on session"})

        # ---- Build a speaker-tagged transcript string ----
        turns: List[Dict[str, Any]] = data.get("transcript") or []
        # Example format:
        # [agent] Hello...
        # [user] I'm fine...
        # ...
        lines: List[str] = []
        for t in turns:
            role = (t.get("role") or "").strip() or "unknown"
            msg = (t.get("message") or "").strip()
            if not msg:
                continue
            lines.append(f"[{role}] {msg}")
        full_text = "\n".join(lines).strip()

        if full_text:
            try:
                # Save the whole thing in one go; also stash raw json piece
                sess.append_transcript(full_text, json_piece=body)
            except Exception:
                log.exception("append_transcript failed for session %s", sess.id)

        # ---- Update session lifecycle ----
        # Treat post_call_transcription as ended.
        try:
            if not sess.started_at:
                sess.started_at = timezone.now()
            sess.status = "ended"
            sess.ended_at = timezone.now()
            meta = sess.meta or {}
            meta.setdefault("eleven_post_call", body)
            meta["eleven_agent_id"] = agent_id
            meta["eleven_conversation_id"] = conversation_id
            sess.meta = meta
            if conversation_id and not sess.vapi_call_id:
                # reuse the same field for continuity
                sess.vapi_call_id = conversation_id
            sess.save(update_fields=["status", "started_at", "ended_at", "meta", "vapi_call_id", "updated_at"])
        except Exception:
            log.exception("Failed to persist session lifecycle for %s", sess.id)

        # ---- Move pipeline stage ----
        # self._safe_transition(
        #     item,
        #     to_stage_code="ai_call_initiated",
        #     to_step_code="ended",
        #     note="ElevenLabs: post_call_transcription",
        # )
        # self._maybe_auto_advance(item)
        try:
            score_company_call_session_task.delay(str(sess.id))
        except Exception:
            log.exception("Failed to enqueue score_company_call_session_task for %s", sess.id)

        return Response({"ok": True})

    # =========================
    # Helpers (same contract as your Vapi handler)
    # =========================

    def _resolve_or_create_session(
        self,
        *,
        sid: Optional[str],
        link_token: Optional[str],
        call_id: Optional[str],
        first_payload: Dict[str, Any],
    ) -> Optional[AiCallSession]:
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

        if not sess and sid and link_token:
            link = (
                AiCallLink.objects
                .select_related("pipeline_item", "company")
                .filter(token=link_token)
                .first()
            )
            if not link:
                log.warning("Webhook auto-create skipped: link_token=%s not found (sid=%s)", link_token, sid)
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
                        meta={"created_via": "eleven_webhook_auto", "first_payload": first_payload},
                    )
                    log.info("Webhook auto-created session id=%s for link=%s", sid, link.id)
            except IntegrityError:
                sess = AiCallSession.objects.filter(id=sid).first()

        return sess

    @staticmethod
    def _safe_transition(item, *, to_stage_code: str, to_step_code: Optional[str] = None, note: str = "") -> None:
        try:
            kwargs = {"to_stage_code": to_stage_code, "note": note}
            if to_step_code:
                kwargs["to_step_code"] = to_step_code
            item.transition_to_codes(**kwargs)
        except Exception:
            log.exception("Stage transition failed for item %s → %s/%s", getattr(item, "id", None), to_stage_code, to_step_code)

    @staticmethod
    def _maybe_auto_advance(item) -> None:
        try:
            cur_tpl = item.current_stage.template if item.current_stage else None
            next_code = getattr(cur_tpl, "next_code", None)
            if cur_tpl and cur_tpl.code == "ai_call_initiated" and next_code:
                item.transition_to_codes(to_stage_code=next_code, note="Auto via ElevenLabs: post_call_transcription")
        except Exception:
            log.exception("Auto-advance failed for item %s", getattr(item, "id", None))
