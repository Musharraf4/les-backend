# company_pipeline/management/commands/distribute_pipeline_items.py
from __future__ import annotations

from typing import Optional, Dict

from django.core.management.base import BaseCommand, CommandError
from django.db.models import Count

from company_pipeline.models import Pipeline, PipelineItem

# Stage 1 (source)
SOURCE_STAGE_CODE = "data_validation"

# Stages we want to ensure have >= min_per_stage items
TARGET_STAGE_CODES = ["data_validation", "email_outreach", "ai_call_initiated"]

# Optional default sub-step when moving into a stage
DEFAULT_STEP_FOR_STAGE: Dict[str, str] = {
    "email_outreach": "queued",
    "ai_call_initiated": "initiated",
    # data_validation has no steps; ai_analysis/human_review are not targets here
}


class Command(BaseCommand):
    help = (
        "Distribute PipelineItems from the first stage (data_validation) into "
        "other stages so that data_validation, email_outreach, and "
        "ai_call_initiated each have at least N items per pipeline "
        "(where possible). human_review is never used as a target."
    )

    def add_arguments(self, parser):
        parser.add_argument(
            "--pipeline",
            help="Pipeline UUID to process. If omitted, process ALL pipelines.",
        )
        parser.add_argument(
            "--min-per-stage",
            type=int,
            default=1500,
            help="Minimum number of items to keep/achieve per stage (default 1500).",
        )
        parser.add_argument(
            "--dry-run",
            action="store_true",
            help="Show what would happen without writing to the DB.",
        )

    def handle(self, *args, **opts):
        pipeline_id: Optional[str] = opts.get("pipeline")
        min_per_stage: int = int(opts.get("min_per_stage") or 1500)
        dry_run: bool = bool(opts.get("dry_run"))

        if pipeline_id:
            try:
                pipelines = [Pipeline.objects.get(id=pipeline_id)]
            except Pipeline.DoesNotExist:
                raise CommandError(f"Pipeline not found: {pipeline_id}")
        else:
            pipelines = list(Pipeline.objects.all().only("id", "name"))

        self.stdout.write(self.style.NOTICE(
            f"Distributing items FROM stage '{SOURCE_STAGE_CODE}' "
            f"INTO stages {TARGET_STAGE_CODES} (excluding human_review). "
            f"min_per_stage={min_per_stage}; mode={'DRY RUN' if dry_run else 'LIVE'}"
        ))

        for pipeline in pipelines:
            self.stdout.write(self.style.HTTP_INFO(f"→ Pipeline {pipeline.id} · {pipeline.name}"))

            # ---- Count items in each stage (by StageTemplate.code) ----
            stage_counts_qs = (
                PipelineItem.objects.filter(pipeline=pipeline)
                .values("current_stage__template__code")
                .annotate(c=Count("id"))
            )
            stage_counts: Dict[str, int] = {
                row["current_stage__template__code"]: row["c"] for row in stage_counts_qs
            }

            src_count = stage_counts.get(SOURCE_STAGE_CODE, 0)
            if src_count == 0:
                self.stdout.write(self.style.WARNING(
                    f"No items in source stage '{SOURCE_STAGE_CODE}' for this pipeline."
                ))
                continue

            # How many items we MUST keep in data_validation
            must_keep_in_source = min_per_stage
            movable_from_source = max(0, src_count - must_keep_in_source)

            if movable_from_source <= 0:
                self.stdout.write(self.style.WARNING(
                    f"Stage '{SOURCE_STAGE_CODE}' has {src_count} items; "
                    f"cannot move any while keeping at least {min_per_stage} there."
                ))
                continue

            # ---- Compute deficits for each target stage (except the source itself) ----
            deficits: Dict[str, int] = {}
            for code in TARGET_STAGE_CODES:
                current = stage_counts.get(code, 0)
                if code == SOURCE_STAGE_CODE:
                    # We don't try to fill source from itself
                    deficits[code] = 0
                    continue
                deficits[code] = max(0, min_per_stage - current)

            total_needed = sum(deficits.values())
            if total_needed == 0:
                self.stdout.write(self.style.SUCCESS(
                    "All target stages already meet min_per_stage; nothing to do."
                ))
                continue

            # Cap by how many items we are allowed to move out of source
            total_to_move = min(total_needed, movable_from_source)

            # ---- Pick items FROM source stage in a stable order ----
            source_qs = (
                PipelineItem.objects
                .filter(
                    pipeline=pipeline,
                    current_stage__template__code=SOURCE_STAGE_CODE,
                )
                .order_by("created_at")
            )
            # Only take as many as we are allowed to move
            source_items = list(source_qs[:total_to_move])
            available = len(source_items)

            if available == 0:
                self.stdout.write(self.style.WARNING(
                    "No source items available after applying movable_from_source cap."
                ))
                continue

            if available < total_needed:
                self.stdout.write(self.style.WARNING(
                    f"Need {total_needed} items to fully satisfy min_per_stage={min_per_stage}, "
                    f"but can only move {available} from '{SOURCE_STAGE_CODE}' while keeping "
                    f"{must_keep_in_source} in that stage. Will partially fill deficits."
                ))

            idx = 0
            moved_total = 0

            # Fill stages in a fixed order (email_outreach first, then ai_call_initiated)
            for stage_code in TARGET_STAGE_CODES:
                if stage_code == SOURCE_STAGE_CODE:
                    continue  # never move INTO the source stage from itself

                need = deficits[stage_code]
                if need <= 0:
                    continue

                for _ in range(need):
                    if idx >= available:
                        break

                    item = source_items[idx]
                    idx += 1

                    step_code = DEFAULT_STEP_FOR_STAGE.get(stage_code)
                    note = f"Bulk distribution: {SOURCE_STAGE_CODE} → {stage_code}"

                    if dry_run:
                        if step_code:
                            self.stdout.write(
                                f"[dry-run] Would move item {item.id} to stage={stage_code}, step={step_code}"
                            )
                        else:
                            self.stdout.write(
                                f"[dry-run] Would move item {item.id} to stage={stage_code}"
                            )
                    else:
                        if step_code:
                            item.transition_to_codes(
                                to_stage_code=stage_code,
                                to_step_code=step_code,
                                note=note,
                            )
                        else:
                            item.transition_to_codes(
                                to_stage_code=stage_code,
                                note=note,
                            )

                    moved_total += 1

            self.stdout.write(self.style.SUCCESS(
                f"Pipeline {pipeline.id}: moved {moved_total} items out of '{SOURCE_STAGE_CODE}'. "
                f"Source had {src_count}, kept at least {must_keep_in_source}."
            ))

        if dry_run:
            self.stdout.write(self.style.WARNING("Dry-run complete; no DB changes were committed."))
