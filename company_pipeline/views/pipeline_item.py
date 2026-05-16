from __future__ import annotations

import re

from django.db import transaction
from django.db.models import Prefetch, Window, F, Value, Q, FloatField
from django.db.models.functions import RowNumber, Lower, Greatest, Coalesce
from django.shortcuts import get_object_or_404
from django.contrib.postgres.search import SearchQuery, SearchRank, TrigramSimilarity
from django.db.models import Func

from rest_framework import viewsets, status
from rest_framework.permissions import IsAuthenticated
from rest_framework.response import Response
from rest_framework.parsers import JSONParser
from rest_framework.decorators import action


from core.pagination import LargeListCursorPagination

from ..models import PipelineStage, PipelineItem, PipelineTransition, CompanyCallScore
from ..serializers import PipelineItemSerializer


class ImmutableUnaccent(Func):
    """
    Wraps the immutable_unaccent(text) function we created in Postgres.
    """
    function = 'immutable_unaccent'
    arity = 1


class PipelineItemViewSet(viewsets.ModelViewSet):
    """
    Pipeline Items API with fast multi-field search.

    Search:
      GET /api/pipeline-items/?q=<query>
        - Searches Company fields: website, email, target_name, industry
        - Uses:
            * GIN on company.search_text (full-text over target_name+industry)
            * GIN(TRGM) on immutable_unaccent(lower(website|email|target_name|industry))

    Filters (composable):
        - pipeline:      UUID of Pipeline
        - stage:         UUID of PipelineStage (current_stage)
        - company:       UUID of Company
        - file:          UUID of FileUpload (via pipeline)
        - stage_name:    case-insensitive contains on current_stage.name
        - stage_order:   exact integer order of current_stage
        - stage_code:    StageTemplate.code of current_stage

    Ordering:
        - When ?q= is present → rank desc, sim_best desc, id
        - Otherwise → id (stable)

    Pagination:
        - LargeListCursorPagination (cursor-based)
    """
    queryset = PipelineItem.objects.all().select_related(
        "pipeline", "company", "current_stage", "current_stage__template", "pipeline__owner"
    )
    serializer_class = PipelineItemSerializer
    permission_classes = [IsAuthenticated]
    parser_classes = [JSONParser]
    pagination_class = LargeListCursorPagination

    def _apply_search(self, qs, term: str):
        term = (term or "").strip()
        if not term:
            return qs

        # Length for threshold decisions (ignore spaces)
        t_len = len(term.replace(" ", ""))

        # ---------- 1) Full-text (prefix) query ----------
        ft_query = None
        if t_len >= 3:
            # Convert:  "hello ho" -> "hello:* & ho:*"
            words = [w for w in re.split(r"\s+", term) if w]
            if words:
                raw_tsquery = " & ".join(f"{w}:*" for w in words)
                ft_query = SearchQuery(raw_tsquery, search_type="raw", config="simple")

        # ---------- 2) Trigram threshold ----------
        if t_len <= 2:
            trigram_threshold = 0.0
        elif t_len == 3:
            trigram_threshold = 0.25
        else:
            trigram_threshold = 0.25

        # ---------- 3) Annotate ranking ----------
        qs = qs.annotate(
            rank=Coalesce(
                SearchRank(F("company__search_text"), ft_query) if ft_query else Value(0.0),
                Value(0.0),
            ),
            sim_web=TrigramSimilarity(
                Lower(F("company__website")),
                Lower(Value(term)),
            ),
            sim_email=TrigramSimilarity(
                Lower(F("company__email")),
                Lower(Value(term)),
            ),
            sim_name=TrigramSimilarity(
                Lower(F("company__target_name")),
                Lower(Value(term)),
            ),
            sim_ind=TrigramSimilarity(
                Lower(F("company__industry")),
                Lower(Value(term)),
            ),
        )

        # ---------- 4) Filter ----------
        filter_q = Q()

        # full-text filter for len >= 3
        if ft_query is not None:
            filter_q |= Q(rank__gt=0.0)

        # ultra-short (len <= 2) → require substring match
        if t_len <= 2:
            filter_q |= (
                    Q(company__website__icontains=term) |
                    Q(company__email__icontains=term) |
                    Q(company__target_name__icontains=term) |
                    Q(company__industry__icontains=term)
            )
        else:
            # trigram filter
            filter_q |= (
                    Q(sim_web__gt=trigram_threshold) |
                    Q(sim_email__gt=trigram_threshold) |
                    Q(sim_name__gt=trigram_threshold) |
                    Q(sim_ind__gt=trigram_threshold)
            )

        qs = qs.filter(filter_q)

        # ---------- 5) Best similarity + ordering ----------
        qs = qs.annotate(
            sim_best=Greatest(F("sim_web"), F("sim_email"), F("sim_name"), F("sim_ind"))
        ).order_by(
            F("rank").desc(nulls_last=True),
            F("sim_best").desc(nulls_last=True),
            "id",
        )

        return qs

    def get_queryset(self):
        # ---- latest score subquery ----
        latest_only = (
            CompanyCallScore.objects
            .only(
                "id",
                "weights_sum",
                "weighted_sum",
                "score_index_0to100",
                "score_quality_0to1",
                "pipeline_item_id",
                "sales",
                "ebitda",
                "expected_value",
                "capital_required",
                "pdf_url",
                "created_at",
            )
            .annotate(
                rn=Window(
                    expression=RowNumber(),
                    partition_by=[F("pipeline_item_id")],
                    order_by=F("created_at").desc(),
                )
            )
            .filter(rn=1)
        )

        qs = (
            PipelineItem.objects
            .select_related(
                "pipeline", "company",
                "current_stage", "current_stage__template",
                "pipeline__owner",
                "current_step", "current_step__template",
            )
            .prefetch_related(
                Prefetch("deal_scores", queryset=latest_only, to_attr="latest_score_only")
            )
            .order_by("id")
        )

        p = self.request.query_params

        # ---- normal filters (pipeline, stage, etc.) ----
        if p.get("pipeline"):   qs = qs.filter(pipeline_id=p["pipeline"])
        if p.get("stage"):      qs = qs.filter(current_stage_id=p["stage"])
        if p.get("company"):    qs = qs.filter(company_id=p["company"])
        if p.get("file"):       qs = qs.filter(pipeline__file_id=p["file"])
        if p.get("stage_name"): qs = qs.filter(current_stage__name__icontains=p["stage_name"])
        if p.get("stage_order"):
            try:
                qs = qs.filter(current_stage__order=int(p["stage_order"]))
            except ValueError:
                pass
        if p.get("stage_code"): qs = qs.filter(current_stage__template__code=p["stage_code"])

        # ---- 1) GLOBAL search (coarse filter across everything) ----
        global_term = (p.get("global") or p.get("global_query") or "").strip()
        if global_term:
            qs = self._apply_search(qs, global_term)

        # ---- 2) Local search `q` (nested within global + stage filters) ----
        q_term = (p.get("q") or "").strip()
        if q_term:
            # This re-applies rank/sim annotations and overrides ordering,
            # but now only inside the already-filtered global subset.
            qs = self._apply_search(qs, q_term)

        return qs

    @action(detail=True, methods=["post"], url_path="move")
    def move(self, request, pk=None):
        """
        Move a PipelineItem to a new stage by *stage code*, e.g.:
          POST /api/pipeline-items/<id>/move/
          { "to_stage": "human_review", "note": "Manual override" }
        """
        item = self.get_object()
        self.check_object_permissions(request, item)

        to_stage_code = request.data.get("to_stage")
        note = request.data.get("note")

        if not to_stage_code:
            return Response({"error": "to_stage is required"}, status=status.HTTP_400_BAD_REQUEST)

        # Resolve per-pipeline stage from the global StageTemplate.code
        try:
            to_stage = item.pipeline.get_stage_by_code(to_stage_code)
        except PipelineStage.DoesNotExist:
            return Response(
                {"error": f"Invalid stage code: {to_stage_code}"},
                status=status.HTTP_400_BAD_REQUEST,
            )

        with transaction.atomic():
            # Use your model helper so transitions + websockets work the same everywhere
            # and you don't have to manually create PipelineTransition here.
            prev_stage_id = item.current_stage_id
            item = item.transition_to_stage(to_stage, note=note or f"Manual move to {to_stage_code}")

        # Return updated item
        serializer = self.get_serializer(item)
        return Response(serializer.data, status=status.HTTP_200_OK)

    @action(detail=True, methods=["post"], url_path="archive")
    @transaction.atomic
    def archive_item(self, request, pk=None):
        """
        Archive a pipeline item (soft hide).
        - Does NOT delete.
        - Removes from websocket updates.
        - Removes from default PipelineItem.objects queries.
        """
        item = self.get_object()  # uses ActivePipelineItemManager, so item must be active
        item.archive()

        return Response(
            {"ok": True, "message": "Pipeline item archived", "item_id": str(item.id)},
            status=status.HTTP_200_OK,
        )

    @action(detail=True, methods=["post"], url_path="unarchive")
    @transaction.atomic
    def unarchive_item(self, request, pk=None):
        """
        Unarchive an archived pipeline item.
        Uses all_objects to fetch the item since archived items
        are not included in the default manager.
        """
        # `get_object()` won't work here because archived items are hidden.
        from company_pipeline.models import PipelineItem

        try:
            item = PipelineItem.all_objects.get(pk=pk)
        except PipelineItem.DoesNotExist:
            return Response(
                {"ok": False, "error": "Invalid item ID"},
                status=status.HTTP_404_NOT_FOUND,
            )

        item.unarchive()

        return Response(
            {"ok": True, "message": "Pipeline item unarchived", "item_id": str(item.id)},
            status=status.HTTP_200_OK,
        )

    @action(detail=False, methods=["get"], url_path="archived")
    def archived_items(self, request):
        """
        List ONLY archived pipeline items.
        Uses all_objects manager (since default manager hides archived ones).
        Supports optional filters:
            ?pipeline=<uuid>
            ?company=<uuid>
            ?file=<uuid>
        """
        from company_pipeline.models import PipelineItem

        qs = PipelineItem.all_objects.filter(is_archived=True)
        p = request.query_params

        # Base select_related for efficiency
        qs = qs.select_related(
            "pipeline",
            "company",
            "current_stage",
            "current_stage__template",
            "current_step",
            "current_step__template",
        )

        # ----- q search (same behavior as main list) -----
        q_term = (p.get("q") or "").strip()
        if q_term:
            qs = self._apply_search(qs, q_term)
        else:
            qs = qs.order_by("-updated_at")

        # ----- Pagination + serialization -----
        page = self.paginate_queryset(qs)
        if page is not None:
            serializer = self.get_serializer(page, many=True)
            return self.get_paginated_response(serializer.data)

        serializer = self.get_serializer(qs, many=True)
        return Response(serializer.data, status=status.HTTP_200_OK)