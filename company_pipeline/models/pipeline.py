# company_pipeline/models.py
from __future__ import annotations
import uuid
from typing import Optional

from django.conf import settings
from django.db import models, transaction
from django.utils import timezone

from company_pipeline.models.pipeline_item_manager import ActivePipelineItemManager
from users.models.userFile import FileUpload
from users.models.company import Company


# =========================
# Stage (major) — GLOBAL
# =========================
class StageTemplate(models.Model):
    """
    Global canonical stage definitions (shared across pipelines).
    Example codes: "data_validation", "email_outreach", "ai_call_initiated", "ai_analysis", "human_review"
    """
    id = models.UUIDField(primary_key=True, default=uuid.uuid4, editable=False)
    code = models.CharField(max_length=50, unique=True, db_index=True)
    default_name = models.CharField(max_length=120)
    default_order = models.PositiveIntegerField()

    next_code = models.CharField(max_length=50, null=True, blank=True)
    default_config = models.JSONField(default=dict, blank=True)

    class Meta:
        ordering = ["default_order"]

    def __str__(self):
        return f"{self.default_order}. {self.default_name} ({self.code})"

    def get_next_template(self) -> Optional["StageTemplate"]:
        if not self.next_code:
            return None
        try:
            return StageTemplate.objects.get(code=self.next_code)
        except StageTemplate.DoesNotExist:
            return None


# =========================
# Step (sub-stage) — GLOBAL
# =========================
class StepTemplate(models.Model):
    """
    Inner sub-stages that belong to a StageTemplate.

    Examples
    - email_outreach: queued, processed, delivered, bounced
    - ai_call_initiated: initiated, in_progress, ended
    """
    id = models.UUIDField(primary_key=True, default=uuid.uuid4, editable=False)
    stage_template = models.ForeignKey(
        StageTemplate, on_delete=models.CASCADE, related_name="step_templates"
    )
    code = models.CharField(max_length=50, db_index=True)  # unique WITHIN the stage_template
    default_name = models.CharField(max_length=120)
    order = models.PositiveIntegerField()

    class Meta:
        unique_together = [("stage_template", "code"), ("stage_template", "order")]
        ordering = ["order"]

    def __str__(self):
        return f"{self.stage_template.code}:{self.order}.{self.default_name} ({self.code})"


# =========================
# Stage (major) — PER PIPELINE
# =========================
class Pipeline(models.Model):
    id = models.UUIDField(primary_key=True, default=uuid.uuid4, editable=False)
    file = models.ForeignKey(FileUpload, on_delete=models.CASCADE, related_name="company_pipelines")
    owner = models.ForeignKey(settings.AUTH_USER_MODEL, on_delete=models.CASCADE, related_name="company_pipelines")
    name = models.CharField(max_length=200, default="Sales Pipeline")
    created_at = models.DateTimeField(auto_now_add=True)

    class Meta:
        indexes = [models.Index(fields=["owner", "file"])]

    def __str__(self):
        return f"{self.name} ({self.file_id})"

    # ---- Helpers to fetch by codes (optimized) ----
    def get_stage_by_code(self, code: str) -> "PipelineStage":
        return PipelineStage.objects.select_related("template").get(
            pipeline=self, template__code=code
        )

    @transaction.atomic
    def get_step_by_codes(self, stage_code: str, step_code: str) -> "PipelineStep":
        """
        Fetch the per-pipeline step; if missing, materialize it from StepTemplate.
        Idempotent, safe for concurrent webhooks.
        """
        try:
            return (PipelineStep.objects
                    .select_related("stage", "template")
                    .get(stage__pipeline=self,
                         stage__template__code=stage_code,
                         template__code=step_code))
        except PipelineStep.DoesNotExist:
            # Lazy-create from templates under the same transaction.
            stage_tpl = StageTemplate.objects.get(code=stage_code)
            step_tpl = StepTemplate.objects.get(stage_template=stage_tpl, code=step_code)
            stage = PipelineStage.objects.get(pipeline=self, template=stage_tpl)

            step, _ = PipelineStep.objects.get_or_create(
                stage=stage,
                template=step_tpl,
                defaults={"name": step_tpl.default_name, "order": step_tpl.order},
            )
            return step


class PipelineStage(models.Model):
    """
    The per-pipeline instance of a global StageTemplate.
    Allows per-pipeline 'order' and name override.
    """
    id = models.UUIDField(primary_key=True, default=uuid.uuid4, editable=False)
    pipeline = models.ForeignKey(Pipeline, on_delete=models.CASCADE, related_name="stages")
    template = models.ForeignKey(
        StageTemplate, on_delete=models.PROTECT, related_name="pipeline_stages", null=True, blank=True
    )
    order = models.PositiveIntegerField()
    name = models.CharField(max_length=120)  # default from template; can be overridden
    config = models.JSONField(default=dict, blank=True)

    class Meta:
        unique_together = [("pipeline", "order"), ("pipeline", "template")]
        ordering = ["order"]
        indexes = [
            models.Index(fields=["pipeline", "order"]),
            models.Index(fields=["pipeline", "template"]),
        ]

    def __str__(self):
        return f"[{self.pipeline_id}] {self.order}. {self.name}>"


# =========================
# Step (sub-stage) — PER PIPELINE
# =========================
class PipelineStep(models.Model):
    """
    Per-pipeline instance of a StepTemplate under a PipelineStage.
    """
    id = models.UUIDField(primary_key=True, default=uuid.uuid4, editable=False)
    stage = models.ForeignKey(PipelineStage, on_delete=models.CASCADE, related_name="steps")
    template = models.ForeignKey(StepTemplate, on_delete=models.PROTECT, related_name="pipeline_steps")
    order = models.PositiveIntegerField()
    name = models.CharField(max_length=120)  # default from StepTemplate; can override
    config = models.JSONField(default=dict, blank=True)

    class Meta:
        unique_together = [("stage", "template"), ("stage", "order")]
        ordering = ["order"]
        indexes = [
            models.Index(fields=["stage", "order"]),
            models.Index(fields=["stage", "template"]),
        ]

    def __str__(self):
        return f"[{self.stage_id}] {self.order}. {self.name}>"


# =========================
# Items & Transitions
# =========================
class PipelineItem(models.Model):
    id = models.UUIDField(primary_key=True, default=uuid.uuid4, editable=False)
    pipeline = models.ForeignKey(Pipeline, on_delete=models.CASCADE, related_name="items")
    company = models.ForeignKey(Company, on_delete=models.CASCADE, related_name="pipeline_items")

    # Major stage + optional sub-stage
    current_stage = models.ForeignKey(PipelineStage, on_delete=models.PROTECT, related_name="items")
    current_step = models.ForeignKey(PipelineStep, on_delete=models.PROTECT, related_name="items", null=True, blank=True)

    created_at = models.DateTimeField(auto_now_add=True)
    updated_at = models.DateTimeField(auto_now=True)

    # Email scheduling/tracking
    scheduled_for = models.DateField(null=True, blank=True, db_index=True)
    batch = models.ForeignKey(
        "company_pipeline.EmailBatch", on_delete=models.SET_NULL, null=True, blank=True,
        related_name="items", db_index=True
    )
    sg_message_id = models.CharField(max_length=120, null=True, blank=True, db_index=True)
    emailed_at = models.DateTimeField(null=True, blank=True)

    is_archived = models.BooleanField(default=False)

    objects = ActivePipelineItemManager()  # default: only non-archived
    all_objects = models.Manager()

    class Meta:
        unique_together = [("pipeline", "company")]
        indexes = [
            models.Index(fields=["pipeline", "current_stage", "id"], name="pi_pip_stage_id_idx_1"),

            # Useful single-column filters
            models.Index(fields=["current_stage"], name="pi_stage"),
            models.Index(fields=["company"], name="pi_company"),
            models.Index(fields=["current_step"], name="pi_step"),
            models.Index(fields=["scheduled_for"], name="pi_sched"),
            models.Index(fields=["sg_message_id"], name="pi_sgmsg"),
            models.Index(fields=["emailed_at"], name="pi_emailed_at"),
            models.Index(fields=["is_archived"], name="pi_archived"),
        ]

    def __str__(self):
        step = f" · {self.current_step.name}" if self.current_step_id else ""
        return f"{self.company.target_name} in {self.pipeline.name} → {self.current_stage.name}{step})"

    def archive(self):
        """Soft-archive item (hide from pipeline + disable movement)."""
        self.is_archived = True
        self.save(update_fields=["is_archived", "updated_at"])
        return self

    def unarchive(self):
        """Restore item back into pipeline."""
        self.is_archived = False
        self.save(update_fields=["is_archived", "updated_at"])
        return self

    # ---------- Atomic transition helpers (no joins while locking) ----------
    @transaction.atomic
    def transition_to_stage(self, to_stage: "PipelineStage", *, note: Optional[str] = None,
                            allow_same: bool = False) -> "PipelineItem":


        if to_stage.pipeline_id != self.pipeline_id:
            raise ValueError("Target stage must belong to the same pipeline")

        # Lock ONLY the PipelineItem row; DO NOT join here
        it = (type(self).all_objects
              .select_for_update()
              .only("id", "pipeline_id", "current_stage_id", "current_step_id")
              .get(pk=self.pk))

        if it.current_stage_id == to_stage.id and not allow_same:
            return (type(self).objects
                    .select_related("current_stage", "current_stage__template",
                                    "current_step", "current_step__template")
                    .get(pk=it.pk))

        prev_stage_id = it.current_stage_id
        prev_step_id = it.current_step_id

        type(self).all_objects.filter(pk=it.pk).update(
            current_stage_id=to_stage.id,
            current_step_id=None,
            updated_at=timezone.now(),
        )

        PipelineTransition.objects.create(
            item_id=it.pk,
            from_stage_id=prev_stage_id,
            to_stage_id=to_stage.id,
            from_step_id=prev_step_id,
            to_step_id=None,
            note=note or (f"Auto transition → stage "
                          f"'{to_stage.template.code if to_stage.template_id else to_stage.name}'"),
        )

        result = (
            type(self).objects
            .select_related(
                "current_stage",
                "current_stage__template",
                "current_step",
                "current_step__template",
            )
            .get(pk=it.pk)
        )

        from company_pipeline.realtime import notify_pipeline_item_stage_change

        transaction.on_commit(
            lambda: notify_pipeline_item_stage_change(
                result,
                event_type="stage_changed",
                previous_stage_id=prev_stage_id,
            )
        )

        return result


    @transaction.atomic
    def transition_to_step(
            self,
            to_step: "PipelineStep",
            *,
            note: Optional[str] = None,
            allow_same: bool = False,
    ) -> "PipelineItem":
        if to_step.stage.pipeline_id != self.pipeline_id:
            raise ValueError("Target step must belong to the same pipeline")

        # Lock the row
        it = (
            type(self).all_objects
            .select_for_update()
            .only("id", "pipeline_id", "current_stage_id", "current_step_id")
            .get(pk=self.pk)
        )

        # Capture original stage/step BEFORE any changes
        original_stage_id = it.current_stage_id
        original_step_id = it.current_step_id

        # -------- 1) Align major stage if needed --------
        if it.current_stage_id != to_step.stage_id:
            type(self).all_objects.filter(pk=it.pk).update(
                current_stage_id=to_step.stage_id,
                current_step_id=None,
                updated_at=timezone.now(),
            )

            PipelineTransition.objects.create(
                item_id=it.pk,
                from_stage_id=original_stage_id,
                to_stage_id=to_step.stage_id,
                from_step_id=original_step_id,
                to_step_id=None,
                note="Auto stage align for sub-stage",
            )

            # Reflect in-memory
            it.current_stage_id = to_step.stage_id
            it.current_step_id = None

        # -------- 2) If step already same and we don't want "same" transitions --------
        if it.current_step_id == to_step.id and not allow_same:
            result = (
                type(self).objects
                .select_related(
                    "current_stage",
                    "current_stage__template",
                    "current_step",
                    "current_step__template",
                )
                .get(pk=it.pk)
            )
            return result

        # -------- 3) Change step --------
        prev_step_id_for_transition = it.current_step_id  # may be None or some step

        type(self).all_objects.filter(pk=it.pk).update(
            current_step_id=to_step.id,
            updated_at=timezone.now(),
        )

        PipelineTransition.objects.create(
            item_id=it.pk,
            from_stage_id=it.current_stage_id,
            to_stage_id=it.current_stage_id,
            from_step_id=prev_step_id_for_transition,
            to_step_id=to_step.id,
            note=note
                 or (
                     f"Auto transition → step "
                     f"'{to_step.template.code if to_step.template_id else to_step.name}'"
                 ),
        )

        # Fetch full instance with relations for serialization
        result = (
            type(self).all_objects
            .select_related(
                "current_stage",
                "current_stage__template",
                "current_step",
                "current_step__template",
            )
            .get(pk=it.pk)
        )

        # -------- 4) Websocket notification AFTER commit --------
        from company_pipeline.realtime import notify_pipeline_item_stage_change

        transaction.on_commit(
            lambda item=result, prev_stage_id=original_stage_id: notify_pipeline_item_stage_change(
                item,
                event_type="stage_changed",  # or "step_changed" if you want a different label
                previous_stage_id=prev_stage_id,
            )
        )

        return result

    @transaction.atomic
    def transition_to_codes(self, *, to_stage_code: Optional[str] = None, to_step_code: Optional[str] = None,
                            note: Optional[str] = None) -> "PipelineItem":
        """
        Jump using codes. If both are provided, we move to the step (auto-aligning stage).
        """
        if to_step_code:
            if not to_stage_code:
                raise ValueError("to_step_code requires to_stage_code")
            to_step = self.pipeline.get_step_by_codes(to_stage_code, to_step_code)
            return self.transition_to_step(to_step, note=note)
        elif to_stage_code:
            to_stage = self.pipeline.get_stage_by_code(to_stage_code)
            return self.transition_to_stage(to_stage, note=note)
        else:
            raise ValueError("Provide at least to_stage_code; optionally to_step_code")


class PipelineTransition(models.Model):
    """
    Auditable transitions capturing both major stage and sub-stage changes.
    """
    id = models.UUIDField(primary_key=True, default=uuid.uuid4, editable=False)
    item = models.ForeignKey(PipelineItem, on_delete=models.CASCADE, related_name="transitions")

    from_stage = models.ForeignKey(PipelineStage, on_delete=models.SET_NULL, null=True, related_name="+")
    to_stage   = models.ForeignKey(PipelineStage, on_delete=models.SET_NULL, null=True, related_name="+")
    from_step  = models.ForeignKey("PipelineStep", on_delete=models.SET_NULL, null=True, blank=True, related_name="+")
    to_step    = models.ForeignKey("PipelineStep", on_delete=models.SET_NULL, null=True, blank=True, related_name="+")

    note = models.CharField(max_length=255, null=True, blank=True)
    created_at = models.DateTimeField(auto_now_add=True)
