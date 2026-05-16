# company_pipeline/management/commands/score_pipeline.py
from __future__ import annotations

import random
from typing import Dict, Any, Optional

from django.core.management.base import BaseCommand, CommandError
from django.utils import timezone

from company_pipeline.models import Pipeline, PipelineItem
from company_pipeline.models.scoring import CompanyCallScore
from company_pipeline.utils.scoring_engine import ScoringEngine  # ⬅️ important

STAGE_CODE_AI_ANALYSIS = "ai_analysis"


class Command(BaseCommand):
    help = (
        "Transitions items to ai_analysis and assigns a SIMULATED score using "
        "the real ScoringEngine structure (metrics, weights, 0–30 total), so "
        "you can render scorecards. Uses threshold on 0–30 scale."
    )

    def add_arguments(self, parser):
        parser.add_argument(
            "--pipeline",
            help="Pipeline UUID to process. If omitted, process ALL pipelines.",
        )
        parser.add_argument(
            "--limit",
            type=int,
            default=0,
            help="Max items to process per run (0 = no limit).",
        )
        parser.add_argument(
            "--threshold",
            type=float,
            default=18.0,
            help="Pass threshold on 0–30 scale (default 18).",
        )
        parser.add_argument(
            "--dry-run",
            action="store_true",
            help="Do not write DB changes; only print what would happen.",
        )
        parser.add_argument(
            "--verbose-items",
            action="store_true",
            help="Print per-item details.",
        )

    # -------- helpers to build random-but-valid extracted dict --------
    def _random_transaction_size(self) -> str:
        return random.choice(["< $500M", "$500M – 1.5B", "> $1.5B"])

    def _random_growth_pct(self) -> str:
        # pick something roughly in 0–30% as string or number-ish
        val = random.choice([5, 12, 25])
        return f"{val}"

    def _choice_from_labels(self, metric: str) -> str:
        labels = ScoringEngine.BUCKETS[metric].get("labels", {})
        # keys are already the canonical label strings
        return random.choice(list(labels.keys()))

    def _build_random_extracted(self) -> Dict[str, Any]:
        """
        Build an 'extracted' dict shaped like OpenAITranscriptExtractor would,
        but with random values drawn from valid label spaces.

        This lets ScoringEngine.score() produce a full metrics breakdown.
        """
        data: Dict[str, Any] = {}

        # Transaction Size
        data["transaction_size_usd"] = self._random_transaction_size()

        # Capital Required
        data["capital_required_profile"] = self._choice_from_labels("Capital Required")

        # Growth
        data["growth_rate_pct"] = self._random_growth_pct()

        # Profitability
        data["profitability"] = self._choice_from_labels("Profitability")

        # Capital Efficiency
        data["capital_efficiency"] = self._choice_from_labels("Capital Efficiency")

        # Relative Value
        data["relative_value"] = self._choice_from_labels("Relative Value")

        # Capital Invested
        data["capital_invested_vs_value"] = self._choice_from_labels("Capital Invested")

        # Worthy
        data["worthy_differentiation"] = self._choice_from_labels("Worthy")

        # Ready
        data["ready_audit"] = self._choice_from_labels("Ready")

        # Eager
        data["eager_listing_intent"] = self._choice_from_labels("Eager")

        # Notes + convenience fields
        data["notes"] = "Simulated scoring run (random but structurally valid)."
        data["sales"] = "unknown"
        data["expected_value"] = "unknown"
        data["capital_required"] = "unknown"

        # cim_fields can be an empty dict for now
        data["cim_fields"] = {}

        return data

    # ------------------------------------------------------------------

    def handle(self, *args, **opts):
        pipeline_id: Optional[str] = opts.get("pipeline")
        limit = int(opts.get("limit") or 0)
        threshold = float(opts.get("threshold"))
        dry_run = bool(opts.get("dry_run"))
        verbose_items = bool(opts.get("verbose_items"))

        # Load pipeline(s)
        if pipeline_id:
            try:
                pipelines = [Pipeline.objects.get(id=pipeline_id)]
            except Pipeline.DoesNotExist:
                raise CommandError(f"Pipeline not found: {pipeline_id}")
        else:
            pipelines = list(Pipeline.objects.all().only("id", "name"))

        total_processed = 0
        total_scored = 0
        total_pass = 0
        total_fail = 0
        total_transitioned = 0

        self.stdout.write(self.style.NOTICE(
            f"Simulated scoring using ScoringEngine (0–30 scale) with pass threshold={threshold}. "
            f"{'DRY RUN' if dry_run else 'LIVE'}"
        ))

        for p in pipelines:
            qs = (
                PipelineItem.objects
                .filter(pipeline=p)
                .select_related(
                    "pipeline",
                    "company",
                    "current_stage",
                    "current_stage__template",
                    "current_step",
                    "current_step__template",
                )
                .order_by("created_at")
            )
            if limit > 0:
                qs = qs[:limit]

            for item in qs.iterator(chunk_size=200):
                total_processed += 1
                company = item.company

                # Transition to ai_analysis (idempotent)
                try:
                    if not dry_run:
                        item = item.transition_to_codes(
                            to_stage_code=STAGE_CODE_AI_ANALYSIS,
                            note="Scoring run: move to AI analysis (simulated score)",
                        )
                    total_transitioned += 1
                except Exception as ex:
                    self.stderr.write(self.style.WARNING(
                        f"[WARN] Could not transition item {item.id} "
                        f"({getattr(company, 'target_name', company.id)}) to '{STAGE_CODE_AI_ANALYSIS}': {ex}"
                    ))
                    # Continue to scoring even if stage transition fails

                # ---- BUILD RANDOM BUT REALISTIC METRICS VIA ScoringEngine ----
                extracted = self._build_random_extracted()
                scored = ScoringEngine.score(extracted)

                score_total_0to30 = scored["score_total_0to30"]  # float
                passed = score_total_0to30 >= threshold
                total_scored += 1
                total_pass += int(passed)
                total_fail += int(not passed)

                if verbose_items:
                    self.stdout.write(
                        f"- Item {item.id} · {getattr(company, 'target_name', company.id)} "
                        f"→ score={score_total_0to30:.2f}/30 "
                        f"({'PASS' if passed else 'FAIL'}), stage={item.current_stage.name}"
                    )

                if not dry_run:
                    # Convenience card copies (safe defaults)
                    sales_text = str(getattr(company, "sales", ""))[:128] if hasattr(company, "sales") else ""
                    ev_text = str(getattr(company, "expected_value", ""))[:128] if hasattr(company, "expected_value") else ""
                    cap_text = str(getattr(company, "capital_required", ""))[:128] if hasattr(company, "capital_required") else ""

                    CompanyCallScore.objects.create(
                        company=company,
                        pipeline_item=item,
                        session=None,  # could wire AiCallSession if desired
                        transcript_text="",
                        extracted=extracted,
                        metrics=scored["metrics"],
                        # Match model fields with normalized totals
                        weights_sum=scored["weights_sum"],                   # == 30
                        weighted_sum=scored["score_total_0to30"],            # 0..30
                        score_quality_0to1=scored["score_quality_0to1"],     # 0..1
                        score_index_0to100=scored["score_index_0to100"],     # 0..100
                        sales=sales_text,
                        expected_value=ev_text,
                        capital_required=cap_text,
                        created_at=timezone.now(),
                    )

                if limit and total_processed >= limit:
                    break
            if limit and total_processed >= limit:
                break

        self.stdout.write(self.style.SUCCESS(
            f"Done. Items processed={total_processed}, transitioned={total_transitioned}, "
            f"scored={total_scored}, pass={total_pass}, fail={total_fail}"
        ))
