from __future__ import annotations

import decimal

from django.utils import timezone
from django.db import transaction
from django.shortcuts import  redirect
from django.shortcuts import get_object_or_404

from rest_framework.views import APIView
from rest_framework.response import Response
from rest_framework.permissions import AllowAny
from rest_framework import permissions, status

from drf_yasg import openapi
from drf_yasg.utils import swagger_auto_schema

from company_pipeline.models import (
    StageTemplate, PipelineStage
)
from company_pipeline.serializers.ai_calling import (
    SessionAttachRequest, OkResponse, CompanyDynamicVariablesSerializer
)
from company_pipeline.utils.ai_calling import frontend_widget_url, frontend_widget_url_eleven_labs
from company_pipeline.models.ai_calling import _token
from company_pipeline.utils.score_email import send_retry_email_for_item_with_link
from company_pipeline.models.ai_calling import AiCallLink, AiCallSession
from company_pipeline.models.scoring import CompanyCallScore
from company_pipeline.models import PipelineItem


class AiCallTrackRedirectView(APIView):
    permission_classes = [permissions.AllowAny]

    @swagger_auto_schema(
        operation_summary="Tracked redirect (counts click, then 302 → frontend)",
        manual_parameters=[
            openapi.Parameter("token", openapi.IN_PATH, type=openapi.TYPE_STRING, required=True),
        ],
        responses={302: "Redirect to frontend", 404: "Not Found"},
        tags=["AI Calling"],
    )
    def get(self, request, token: str) :
        platform = (request.GET.get("platform") or 'vapi').lower()
        call_title = request.GET.get("title")
        link = (
            AiCallLink.objects
            .select_related("pipeline_item", "company")
            .filter(token=token)
            .first()
        )
        if not link:
            return redirect("/404")
        try:
            link.mark_clicked()
        except Exception:
            pass
        dest=''
        if platform in ("eleven-labs",):
            dest = frontend_widget_url_eleven_labs(token, call_title)
        elif platform in ("vapi",):
            dest = frontend_widget_url(token)

        return redirect(dest)


class AiCallSessionInitView(APIView):
    """
    POST /api/ai-call/session/init/

    Body (recommended):
      {
        "token": "<ai_call_link_token>",
        "vapi_call_id": "<optional vapi id>"
      }

    Behavior:
      - Look up AiCallLink by token.
      - For that PipelineItem:
          * delete ALL existing AiCallSession rows (any old attempts)
          * delete ALL CompanyCallScore rows (old scores)
          * transition the item to stage `ai_call_initiated`
      - Create a brand NEW AiCallSession with status "initiated".
      - Return session info.

    This guarantees that every time a new call starts from a **fresh link**,
    you have:
      - clean sessions
      - clean scores
      - clean stage (ai_call_initiated)
    """

    permission_classes = [permissions.AllowAny]

    def post(self, request):
        token = request.data.get("token") or request.query_params.get("token")
        vapi_call_id = request.data.get("vapi_call_id")

        if not token:
            return Response(
                {"detail": "token is required"},
                status=status.HTTP_400_BAD_REQUEST,
            )

        # 1) Resolve link + item
        link = get_object_or_404(
            AiCallLink.objects.select_related("pipeline_item", "pipeline_item__company"),
            token=token,
        )
        item: PipelineItem = link.pipeline_item

        if not item or not item.company:
            return Response(
                {
                    "ok": False,
                    "token": token,
                    "note": "invalid_pipeline_item",
                },
                status=status.HTTP_400_BAD_REQUEST,
            )

        with transaction.atomic():
            # 2) Delete ALL previous sessions for this PipelineItem (any link)
            sess_qs = AiCallSession.objects.filter(pipeline_item=item)
            sessions_deleted = sess_qs.count()
            sess_qs.delete()

            # 3) Delete ALL scores for this PipelineItem
            score_qs = CompanyCallScore.objects.filter(pipeline_item=item)
            scores_deleted = score_qs.count()
            score_qs.delete()

            # 4) Transition item to ai_call_initiated (stage only)
            try:
                item.transition_to_codes(
                    to_stage_code="ai_call_initiated",
                    note="AI call re-started; previous sessions & scores cleared.",
                )
            except Exception:
                # if stage/step not configured, don't break the call
                pass

            # 5) Create a fresh AiCallSession
            session = AiCallSession.objects.create(
                link=link,
                pipeline_item=item,
                company=item.company,
                vapi_call_id=vapi_call_id,
                status="initiated",
                # started_at / ended_at can be set later by your “started/ended” webhooks
            )

        return Response(
            {
                "ok": True,
                "token": token,
                "session_id": str(session.id),
                "vapi_call_id": session.vapi_call_id,
                "sessions_deleted": sessions_deleted,
                "scores_deleted": scores_deleted,
                "current_status": session.status,
                "note": "fresh_call_started_ai_call_initiated",
            },
            status=status.HTTP_200_OK,
        )


class AiCallSessionAttachView(APIView):
    """
    Attach Vapi callId to a session (React calls this when it gets callId).
    Also nudges sub-stage to ai_call_initiated / in_progress.
    """
    permission_classes = [permissions.AllowAny]

    @swagger_auto_schema(
        operation_summary="Attach Vapi callId to session",
        request_body=SessionAttachRequest,
        responses={
            200: OkResponse,
            400: "Bad Request",
            404: "Not Found",
            409: "Link already used / session already attached",
        },
        tags=["AI Calling"],
    )
    def post(self, request):
        ser = SessionAttachRequest(data=request.data)
        if not ser.is_valid():
            return Response({"detail": ser.errors}, status=status.HTTP_400_BAD_REQUEST)

        sid = ser.validated_data["session_id"]
        incoming_call_id = ser.validated_data["vapi_call_id"]

        # from django.db import transaction
        # from django.utils import timezone

        with transaction.atomic():
            # 1) Lock ONLY the AiCallSession row (no joins!).
            try:
                sess = (
                    AiCallSession.objects
                    .select_for_update()                 # no select_related here
                    .only("id", "link_id", "pipeline_item_id", "vapi_call_id", "status", "started_at")
                    .get(id=sid)
                )
            except AiCallSession.DoesNotExist:
                return Response({"ok": False, "error": "session_not_found"}, status=status.HTTP_404_NOT_FOUND)

            # 2) If THIS session already attached → 409 (idempotency rule)
            if sess.vapi_call_id:
                return Response(
                    {
                        "ok": False,
                        "error": "session_already_attached",
                        "detail": f"Session {sess.id} already has vapi_call_id={sess.vapi_call_id}",
                    },
                    status=status.HTTP_409_CONFLICT,
                )

            # 3) Defensive: ensure no other session for this link is already attached.
            # Lock any sibling sessions for the same link to prevent a race.
            if sess.link_id:
                (
                    AiCallSession.objects
                    .select_for_update()
                    .filter(link_id=sess.link_id, vapi_call_id__isnull=False)
                    .exists()
                )
                if AiCallSession.objects.filter(link_id=sess.link_id, vapi_call_id__isnull=False).exclude(id=sess.id).exists():
                    return Response(
                        {
                            "ok": False,
                            "error": "link_already_used",
                            "detail": f"Link {sess.link_id} has already been used by another attached session.",
                        },
                        status=status.HTTP_409_CONFLICT,
                    )

            # 4) Safe to attach now on the locked row
            sess.vapi_call_id = incoming_call_id
            sess.status = "started"
            if not sess.started_at:
                sess.started_at = timezone.now()
            sess.save(update_fields=["vapi_call_id", "status", "started_at", "updated_at"])

            # Pull lightweight IDs before we leave the lock
            pipeline_item_id = sess.pipeline_item_id

        # 5) Stage nudge outside the lock; fetch related objects now (ok if it fails)
        try:
            # Re-fetch just what we need to transition without joins inside the lock
            pi = AiCallSession.objects.select_related(None)  # no-op; kept to emphasize no joins were kept
            from company_pipeline.models import PipelineItem  # import here to avoid circulars if any
            PipelineItem.objects.get(id=pipeline_item_id).transition_to_codes(
                to_stage_code="ai_call_initiated",
                to_step_code="in_progress",
                note="Vapi callId attached",
            )
        except Exception:
            pass

        return Response({"ok": True}, status=status.HTTP_200_OK)


class AiCallLinkTransitionApi(APIView):
    """
    Public endpoint hit when the user opens the web-call page from the CTA link.
    - Marks link 'clicked' analytics
    - Ensures ai_call_initiated stage exists for this pipeline
    - Transitions item → ai_call_initiated.initiated
    """
    AI_CALL_STAGE_CODE = "ai_call_initiated"
    AI_CALL_STEP_CODE = "initiated"
    permission_classes = [permissions.AllowAny]

    token_param = openapi.Parameter(
        "token",
        openapi.IN_PATH,
        description="AiCallLink.token (one-time link token from email CTA)",
        type=openapi.TYPE_STRING,
        required=True,
    )

    @swagger_auto_schema(
        operation_summary="Transition to ai_call_initiated via link token",
        manual_parameters=[token_param],
        responses={
            200: openapi.Schema(
                type=openapi.TYPE_OBJECT,
                properties={
                    "ok": openapi.Schema(type=openapi.TYPE_BOOLEAN),
                    "pipeline_item_id": openapi.Schema(type=openapi.TYPE_STRING),
                    "company_id": openapi.Schema(type=openapi.TYPE_STRING),
                    "stage_code": openapi.Schema(type=openapi.TYPE_STRING),
                    "step_code": openapi.Schema(type=openapi.TYPE_STRING),
                    "link_click_count": openapi.Schema(type=openapi.TYPE_INTEGER),
                },
            ),
            404: "Invalid or unknown token",
        },
        tags=["AI Calling"],
    )
    def post(self, request, token: str):
        # 1) Find the link + related objects
        link = (
            AiCallLink.objects
            .select_related(
                "pipeline_item",
                "pipeline_item__pipeline",
                "pipeline_item__current_stage",
                "pipeline_item__current_stage__template",
                "company",
            )
            .filter(token=token)
            .first()
        )
        if not link:
            return Response({"ok": False, "error": "invalid_token"}, status=status.HTTP_404_NOT_FOUND)

        item: PipelineItem = link.pipeline_item
        pipeline = item.pipeline

        # 2) Mark click analytics (non-fatal if it fails)
        try:
            link.mark_clicked()
        except Exception:
            # avoid failing the transition just because analytics write failed
            pass

        # 3) Ensure the per-pipeline stage exists
        stage_tpl = StageTemplate.objects.filter(code=self.AI_CALL_STAGE_CODE).first()
        if not stage_tpl:
            return Response(
                {"ok": False, "error": f"StageTemplate {self.AI_CALL_STAGE_CODE!r} not found. Run populate_stage_templates."},
                status=status.HTTP_500_INTERNAL_SERVER_ERROR,
            )

        # Create the PipelineStage if missing (idempotent)
        stage, _ = PipelineStage.objects.get_or_create(
            pipeline=pipeline,
            template=stage_tpl,
            defaults={
                "order": stage_tpl.default_order,
                "name": stage_tpl.default_name,
                "config": stage_tpl.default_config or {},
            },
        )

        # 4) Transition → ai_call_initiated.initiated (atomic)
        with transaction.atomic():
            item = (
                PipelineItem.objects
                .select_for_update()
                .get(pk=item.pk)
            )
            # Use your idempotent code-path (auto-creates PipelineStep if missing)
            item.transition_to_codes(
                to_stage_code=self.AI_CALL_STAGE_CODE,
                to_step_code=self.AI_CALL_STEP_CODE,
                note=f"Via link token {token[:6]}…",
            )

        # Re-fetch with relations for response clarity
        item = (
            PipelineItem.objects
            .select_related(
                "current_stage", "current_stage__template",
                "current_step", "current_step__template"
            )
            .get(pk=item.pk)
        )

        stage_code = item.current_stage.template.code if item.current_stage and item.current_stage.template_id else None
        step_code  = item.current_step.template.code if item.current_step and item.current_step.template_id else None

        return Response({
            "ok": True,
            "pipeline_item_id": str(item.id),
            "company_id": str(link.company_id),
            "stage_code": stage_code,
            "step_code": step_code,
            "link_click_count": link.click_count,
        })


class CompanyDynamicVariableView(APIView):
    """
    Public-by-token endpoint:
    GET /api/ai-call/<token>/financials/
    """
    permission_classes = [AllowAny]

    def get(self, request, token: str):
        # Find link → company
        link = get_object_or_404(
            AiCallLink.objects.select_related("company"),
            token=token,
        )
        company = link.company

        # Safely convert numeric fields
        sales_usd = (
            decimal.Decimal(company.latest_available_revenue_usd)
            if company.latest_available_revenue_usd is not None
            else 0
        )

        expected_value_usd = (
            decimal.Decimal(company.latest_pmv_musd)
            if company.latest_pmv_musd is not None
            else 0
        )

        data = {
            "sales": sales_usd,
            "expected_value": expected_value_usd,
        }
        serializer = CompanyDynamicVariablesSerializer(data)
        return Response(serializer.data)


class AiCallStatusView(APIView):
    permission_classes = [AllowAny]

    def get(self, request, token: str):
        """Check if a call has happened for a given link token."""
        link = get_object_or_404(AiCallLink, token=token)
        has_call = AiCallSession.objects.filter(
            link=link,
            vapi_call_id__isnull=False,
        ).exclude(status="error").exists()

        return Response(
            {
                "ok": True,
                "token": token,
                "has_call": has_call,
            },
            status=status.HTTP_200_OK,
        )


class AiCallMarkFailedView(APIView):
    """
    POST /api/ai-call/failed/<token>/

    Behavior:
      - Find AiCallLink by the given *old* token.
      - Mark the latest AiCallSession for this link as `error` (if it exists).
      - Rotate the link token (generate a NEW token for the same PipelineItem).
      - Reset click stats for the link.
      - Send outreach email again using the NEW link.
      - Do NOT delete sessions/scores/transitions here
        (those are cleaned when a NEW call is initiated).

    Response:
      200 OK
      {
        "ok": true,
        "old_token": "<old-token>",
        "new_token": "<new-token>",
        "session_id": "<uuid or null>",
        "email_resent": true/false,
        "note": "marked_error" | "no_session_found"
      }
    """

    permission_classes = [permissions.AllowAny]

    def post(self, request, token: str):
        # 1) Resolve AiCallLink by *old* token
        link = get_object_or_404(
            AiCallLink.objects.select_related("pipeline_item", "pipeline_item__company"),
            token=token,
        )
        item = link.pipeline_item

        if not item or not item.company or not item.company.email:
            return Response(
                {
                    "ok": False,
                    "old_token": token,
                    "note": "invalid_pipeline_item_or_email",
                },
                status=status.HTTP_400_BAD_REQUEST,
            )

        with transaction.atomic():
            # 2) Mark latest session for this link as error (if exists)
            sess = (
                AiCallSession.objects
                .select_for_update()
                .filter(link=link)
                .order_by("-created_at")
                .first()
            )

            if sess:
                now = timezone.now()
                meta = sess.meta or {}
                failures = meta.get("manual_failures") or []
                failures.append(
                    {
                        "ts": now.isoformat(),
                        "reason": "manual_mark_failed_api",
                    }
                )
                meta["manual_failures"] = failures
                sess.meta = meta

                if not sess.started_at:
                    sess.started_at = now
                if not sess.ended_at:
                    sess.ended_at = now

                sess.status = "error"
                sess.save(update_fields=["status", "started_at", "ended_at", "meta", "updated_at"])

                note = "marked_error"
                session_id = str(sess.id)
            else:
                note = "no_session_found"
                session_id = None

            # 3) Rotate the link token → NEW link URL
            old_token = link.token
            link.token = _token()          # new unique token
            link.save(update_fields=["token"])

            new_token = link.token

        # 4) Send email with NEW link (outside transaction)
        try:
            email_resent = send_retry_email_for_item_with_link(item, link)
        except Exception:
            email_resent = False

        return Response(
            {
                "ok": True,
                "old_token": old_token,
                "new_token": new_token,
                "session_id": session_id,
                "email_resent": email_resent,
                "note": note,
            },
            status=status.HTTP_200_OK,
        )
