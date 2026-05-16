# company_pipeline/serializers.py
from rest_framework import serializers

from users.serializers.companySerializer import CompanySerializer
from company_pipeline.models import Pipeline, PipelineStage, PipelineItem, PipelineTransition, PipelineStep, GlobalConfig, \
    CompanyCallScore


class PipelineStageSerializer(serializers.ModelSerializer):
    template_code = serializers.CharField(source="template.code", read_only=True)
    template_default_name = serializers.CharField(source="template.default_name", read_only=True)

    class Meta:
        model = PipelineStage
        fields = ["id", "template", "template_code", "template_default_name", "name", "order"]


class PipelineStepSerializer(serializers.ModelSerializer):
    template_code = serializers.CharField(source="template.code", read_only=True)
    template_default_name = serializers.CharField(source="template.default_name", read_only=True)

    class Meta:
        model = PipelineStep
        fields = ["id", "template", "template_code", "template_default_name", "name", "order"]

class PipelineSerializer(serializers.ModelSerializer):
    stages = PipelineStageSerializer(many=True, read_only=True)
    class Meta:
        model = Pipeline
        fields = ["id", "file", "owner", "name", "created_at", "stages"]
        read_only_fields = ["id", "owner", "created_at", "stages"]

class CompanyCallScoreSerializer(serializers.ModelSerializer):
    class Meta:
        model = CompanyCallScore
        fields = [
            "id",
            "weights_sum",
            "weighted_sum",
            "score_index_0to100",
            "score_quality_0to1",
            "sales",
            "ebitda",
            "expected_value",
            "capital_required",
            "extracted",
            "metrics",
            "coverage_0to1",
            "pdf_url"
        ]
        read_only_fields = fields

class PipelineItemSerializer(serializers.ModelSerializer):
    company = CompanySerializer(read_only=True)
    stage = PipelineStageSerializer(source="current_stage", read_only=True)
    step = PipelineStepSerializer(source="current_step", read_only=True)
    score = serializers.SerializerMethodField()
    class Meta:
        model = PipelineItem
        fields = ["id", "pipeline", "company", "current_stage", "stage", "step", "score", "created_at", "updated_at"]
        read_only_fields = ["id", "created_at", "updated_at", "stage", "step"]

    def get_score(self, obj):
        # deal_scores is prefetched (ordered -created_at)
        qs = getattr(obj, "deal_scores", None)
        if qs is None:
            return None
        latest = qs.first()
        if not latest:
            return None
        return CompanyCallScoreSerializer(latest).data

class PipelineTransitionSerializer(serializers.ModelSerializer):
    class Meta:
        model = PipelineTransition
        fields = ["id", "item", "from_stage", "to_stage", "note", "created_at"]
        read_only_fields = ["id", "created_at"]


class GlobalConfigSerializer(serializers.ModelSerializer):
    class Meta:
        model = GlobalConfig
        fields = ["file_template"]
