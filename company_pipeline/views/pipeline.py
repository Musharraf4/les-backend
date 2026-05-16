# company_pipeline/views.py (relevant parts)
from __future__ import annotations

from django.db import transaction
from django.db.models import Prefetch, OuterRef, Subquery, Value, DateTimeField, FloatField, Window, F
from django.db.models.functions import Coalesce, RowNumber
from django.http import StreamingHttpResponse
from django.shortcuts import get_object_or_404
from rest_framework import viewsets
from rest_framework.exceptions import ValidationError
from rest_framework.permissions import IsAuthenticated
from rest_framework.response import Response
from rest_framework.parsers import JSONParser
from rest_framework.decorators import action
import orjson

from core.pagination import LargeListCursorPagination
from users.models.userFile import FileUpload
from users.models.company import Company

from ..models import Pipeline, PipelineStage, PipelineItem, PipelineTransition, StageTemplate, EmailBatch, PipelineStep, \
    StepTemplate, GlobalConfig, CompanyCallScore
from ..realtime import notify_pipeline_item_stage_change
from ..serializers import PipelineSerializer, PipelineStageSerializer, PipelineItemSerializer, GlobalConfigSerializer
from ..tasks import plan_and_schedule_from_validation_task


class PipelineViewSet(viewsets.ModelViewSet):
    queryset = Pipeline.objects.all().select_related("file", "owner")
    serializer_class = PipelineSerializer
    permission_classes = [IsAuthenticated]
    parser_classes = [JSONParser]

    def perform_create(self, serializer):
        body = self.request.data or {}
        file_id = body.get("file")
        file_obj = get_object_or_404(FileUpload, id=file_id)
        if file_obj.pipeline_created:
            raise ValidationError({"error": "Already added to pipeline"})

        owner = self.request.user
        if self.request.user.is_superuser and body.get("owner"):
            from django.contrib.auth import get_user_model
            User = get_user_model()
            owner = get_object_or_404(User, id=body["owner"])

        with transaction.atomic():
            pipeline = serializer.save(owner=owner)

            # 1) Create stages from global templates
            templates = list(StageTemplate.objects.all().order_by("default_order"))
            PipelineStage.objects.bulk_create([
                PipelineStage(pipeline=pipeline, template=t, order=t.default_order, name=t.default_name)
                for t in templates
            ])

            # 2) Materialize steps for each stage (from StepTemplate)
            stage_by_tpl = {
                ps.template_id: ps
                for ps in PipelineStage.objects.filter(pipeline=pipeline).select_related("template")
            }
            step_tpls = (StepTemplate.objects
                         .select_related("stage_template")
                         .filter(stage_template_id__in=stage_by_tpl.keys())
                         .order_by("stage_template__default_order", "order"))

            PipelineStep.objects.bulk_create([
                PipelineStep(
                    stage=stage_by_tpl[st_t.stage_template_id],
                    template=st_t,
                    name=st_t.default_name,
                    order=st_t.order,
                )
                for st_t in step_tpls
            ])

            # 3) First stage is data_validation (order=1)
            first_stage = PipelineStage.objects.get(pipeline=pipeline, order=1)

            # 4) Add all companies into data_validation
            company_ids = list(Company.objects.filter(file=file_obj, is_validated=True).values_list("id", flat=True))
            PipelineItem.objects.bulk_create([
                PipelineItem(pipeline=pipeline, company_id=cid, current_stage=first_stage)
                for cid in company_ids
            ])

            file_obj.pipeline_created = True
            file_obj.save(update_fields=["pipeline_created"])
            # if company_ids:
            #     # We re-query to get full instances with stage/template for serialization
            #     new_items_qs = (
            #         PipelineItem.objects
            #         .filter(pipeline=pipeline)
            #         .select_related("current_stage", "current_stage__template", "current_step")
            #     )
            #
            #     def _notify_created_batch():
            #         for it in new_items_qs:
            #             # previous_stage_id=None because this is the first stage
            #             notify_pipeline_item_stage_change(
            #                 it,
            #                 event_type="created",
            #                 previous_stage_id=None,
            #             )
            #
            # transaction.on_commit(_notify_created_batch)
        transaction.on_commit(lambda: plan_and_schedule_from_validation_task.delay(
            immediate_buffer_seconds=5,
            pipeline_id=str(pipeline.id),
        ))

    @action(detail=True, methods=["get"], url_path="board")
    def board(self, request, pk=None):
        pipeline = self.get_object()
        stages = list(pipeline.stages.all().order_by("order"))
        stage_map = {s.id: {"stage": PipelineStageSerializer(s).data, "count": 0, "items": []} for s in stages}

        items = (PipelineItem.objects
                 .filter(pipeline=pipeline)
                 .select_related("company", "current_stage", "current_stage__template")
                 .order_by("current_stage__order", "company__target_name"))

        serialized = PipelineItemSerializer(items, many=True).data
        for itm, sdata in zip(items, serialized):
            bucket = stage_map[itm.current_stage_id]
            bucket["items"].append(sdata)
            bucket["count"] += 1

        columns = [stage_map[s.id] for s in stages]
        return Response({"pipeline": PipelineSerializer(pipeline).data, "columns": columns}, status=200)


class GlobalConfigView(viewsets.ModelViewSet):
    queryset = GlobalConfig.objects.all()
    serializer_class = GlobalConfigSerializer
    permission_classes = [IsAuthenticated]
    http_method_names = ['get']