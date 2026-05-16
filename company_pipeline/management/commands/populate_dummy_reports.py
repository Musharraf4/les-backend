# company_pipeline/management/commands/populate_dashboard_demo_data.py
from __future__ import annotations

import random
from datetime import timedelta

from django.core.management.base import BaseCommand
from django.utils import timezone
from django.db import transaction

from company_pipeline.models import (
    PipelineItem,
    PipelineStage,
    StageTemplate,
)
from company_pipeline.models.ai_calling import AiCallLink, AiCallSession
from company_pipeline.models.scoring import CompanyCallScore


class Command(BaseCommand):
    help = (
        "Populate demo AI calling + scoring data so that the "
        "GlobalCallPerformanceStatsView dashboard API has data to display."
    )

    def add_arguments(self, parser):
        parser.add_argument(
            "--days",
            type=int,
            default=30,
            help="How many days back to generate data for (default: 30).",
        )
        parser.add_argument(
            "--max-calls-per-item",
            type=int,
            default=3,
            help="Maximum number of calls per PipelineItem (default: 3).",
        )
        parser.add_argument(
            "--shortlist-prob",
            type=float,
            default=0.4,
            help="Probability (0–1) that a given call is treated as shortlisted "
                 "and the PipelineItem is moved to human_review (default: 0.4).",
        )

    @transaction.atomic
    def handle(self, *args, **options):
        days = options["days"]
        max_calls_per_item = options["max_calls_per_item"]
        shortlist_prob = options["shortlist_prob"]

        now = timezone.now()
        start_dt = now - timedelta(days=days)

        self.stdout.write(self.style.WARNING(
            f"Generating demo data for last {days} days "
            f"(max {max_calls_per_item} calls per item, "
            f"shortlist_prob={shortlist_prob})..."
        ))

        # Ensure we have a human_review stage template
        try:
            human_stage_tpl = StageTemplate.objects.get(code="human_review")
        except StageTemplate.DoesNotExist:
            self.stderr.write(
                self.style.ERROR(
                    "No StageTemplate with code='human_review' found. "
                    "Create that first (it's required for 'shortlisted' stats)."
                )
            )
            return

        # Map pipelines -> their human_review PipelineStage (if exists)
        human_review_stages = {
            ps.pipeline_id: ps
            for ps in PipelineStage.objects.filter(template=human_stage_tpl)
        }

        items_qs = (
            PipelineItem.objects
            .select_related("company", "pipeline", "current_stage", "current_stage__template")
            .order_by("-created_at")
        )

        items = list(items_qs[:200])  # limit so we don't explode demo data
        if not items:
            self.stdout.write(self.style.WARNING("No PipelineItem records found. Nothing to do."))
            return

        created_sessions = 0
        created_scores = 0

        for item in items:
            # Ensure emailed_at is set (so email → call ratio works)
            if item.emailed_at is None:
                item.emailed_at = start_dt + timedelta(
                    days=random.randint(0, days),
                    seconds=random.randint(0, 86400),
                )
                item.save(update_fields=["emailed_at"])

            # Ensure AiCallLink exists
            link, _ = AiCallLink.objects.get_or_create(
                pipeline_item=item,
                defaults={"company": item.company},
            )

            num_calls = random.randint(0, max_calls_per_item)
            for _ in range(num_calls):
                ended_at = start_dt + timedelta(
                    days=random.randint(0, days),
                    seconds=random.randint(0, 86400),
                )
                started_at = ended_at - timedelta(minutes=random.randint(3, 20))

                session = AiCallSession.objects.create(
                    link=link,
                    pipeline_item=item,
                    company=item.company,
                    vapi_call_id=f"demo-{item.id}-{random.randint(1000, 9999)}",
                    status="ended",
                    started_at=started_at,
                    ended_at=ended_at,
                    transcript_text="Demo transcript text for dashboard testing.",
                )
                created_sessions += 1

                # Random score between 0 and 30 (weighted_sum)
                weighted_sum = round(random.uniform(0, 30), 2)
                weights_sum = 30.0
                score_quality_0to1 = weighted_sum / weights_sum
                score_index_0to100 = round(score_quality_0to1 * 100.0, 1)

                CompanyCallScore.objects.create(
                    company=item.company,
                    pipeline_item=item,
                    session=session,
                    transcript_text=session.transcript_text,
                    extracted={},
                    metrics={},
                    weights_sum=weights_sum,
                    weighted_sum=weighted_sum,
                    score_quality_0to1=score_quality_0to1,
                    score_index_0to100=score_index_0to100,
                    sales="Demo sales",
                    expected_value="Demo expected value",
                    capital_required="Demo capital",
                    created_at=ended_at,
                )
                created_scores += 1

                # With some probability, mark this item as shortlisted (human_review)
                if random.random() < shortlist_prob:
                    hr_stage = human_review_stages.get(item.pipeline_id)
                    if hr_stage and item.current_stage_id != hr_stage.id:
                        item.current_stage = hr_stage
                        item.save(update_fields=["current_stage"])

        self.stdout.write(self.style.SUCCESS(
            f"Created {created_sessions} AiCallSession records "
            f"and {created_scores} CompanyCallScore records."
        ))
