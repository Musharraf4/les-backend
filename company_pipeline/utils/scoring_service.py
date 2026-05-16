from __future__ import annotations

import logging
from decimal import Decimal, InvalidOperation
from typing import Optional

from django.db import transaction

from company_pipeline.models import StepTemplate
from company_pipeline.models.scoring import CompanyCallScore
from company_pipeline.models.ai_calling import AiCallSession
from company_pipeline.utils.openai_call_transcript_extraction import OpenAITranscriptExtractor
from company_pipeline.utils.scoring_engine import ScoringEngine
from users.models import Company

log = logging.getLogger(__name__)


class CompanyCallScorer:
    """
    Orchestrates: load session → extract (OpenAI) → score → persist CompanyCallScore.
    Uses a 30-point scoring system (weights_sum=30, weighted_sum=0..30).
    """

    def __init__(self, extractor: Optional[OpenAITranscriptExtractor] = None):
        self.extractor = extractor or OpenAITranscriptExtractor()

    @staticmethod
    def _maybe_auto_advance(item) -> None:
        """
        Minimal auto-advance:
        - If in 'ai_call_initiated' and there are sub-steps, move to the next step by order.
        - If already at last sub-step (or no sub-steps exist), jump to StageTemplate.next_code.
        """
        try:
            cur_stage = item.current_stage
            cur_tpl = getattr(cur_stage, "template", None)
            if not cur_tpl:
                return

            if cur_tpl.code != "ai_call_initiated":
                return  # do nothing for other stages

            # Try next step first (if this stage defines steps)
            step_tpls = list(StepTemplate.objects.filter(
                stage_template=cur_tpl
            ).order_by("order"))

            if step_tpls:
                # If not on any step yet, go to first; else go to next by order; else fall through to stage advance
                if item.current_step_id is None:
                    first = step_tpls[0]
                    to_step = item.pipeline.get_step_by_codes(cur_tpl.code, first.code)
                    item.transition_to_step(to_step, note="Auto via scoring: first step")
                    return
                else:
                    curr_order = item.current_step.order
                    next_tpl: Optional[StepTemplate] = next((st for st in step_tpls if st.order > curr_order), None)
                    if next_tpl:
                        to_step = item.pipeline.get_step_by_codes(cur_tpl.code, next_tpl.code)
                        item.transition_to_step(to_step, note=f"Auto via scoring: next step '{next_tpl.code}'")
                        return

            # No steps or already at the last step → hop to next stage if defined
            next_code = getattr(cur_tpl, "next_code", None)
            if next_code:
                item.transition_to_codes(
                    to_stage_code=next_code,
                    note="Auto via scoring: post_call_transcription"
                )

        except Exception:
            log.exception("Auto-advance failed for item %s", getattr(item, "id", None))

    def score_session(self, session: AiCallSession) -> Optional[CompanyCallScore]:
        # Idempotency: OneToOne prevents duplicates; check early to avoid extra OpenAI calls
        existing = getattr(session, "deal_score", None)  # fixes related_name mismatch
        if existing:
            return existing

        transcript = (session.transcript_text or "").strip()
        if not transcript:
            return None

        extracted = self.extractor.extract(transcript)
        scored = ScoringEngine.score(extracted)

        def _to_decimal(val):
            if val in (None, "", "unknown", "n/a", "na", "nil"):
                return None
            try:
                cleaned = str(val).replace(",", "").strip()
                if not cleaned:
                    return None
                return Decimal(cleaned)
            except (InvalidOperation, ValueError, TypeError):
                return None

        with transaction.atomic():
            company = (
                Company.objects
                .select_for_update()
                .get(pk=session.company_id)
            )

            obj = CompanyCallScore.objects.create(
                company=session.company,
                pipeline_item=session.pipeline_item,
                session=session,
                transcript_text=transcript,
                extracted=extracted,
                metrics=scored["metrics"],
                # Store normalized 30-point totals in existing fields:
                weights_sum=scored["weights_sum"],                 # == 30
                weighted_sum=scored["score_total_0to30"],          # 0..30
                score_quality_0to1=scored["score_quality_0to1"],   # 0..1
                score_index_0to100=scored["score_index_0to100"],   # 0..100
                coverage_0to1=scored.get("coverage_0to1", 1.0),
                sales=str(extracted.get("sales") or ""),
                ebitda=str(extracted.get("ebitda") or ""),
                expected_value=str(extracted.get("expected_value") or ""),
                capital_required=str(extracted.get("capital_required") or ""),
            )

            fields_to_update = []

            # SALES → latest_available_revenue_usd
            sales_dec = _to_decimal(extracted.get("sales"))
            if sales_dec is not None:
                company.latest_available_revenue_usd = sales_dec
                fields_to_update.append("latest_available_revenue_usd")

            # EBITA → ebitda_usd
            ebitda_dec = _to_decimal(extracted.get("ebitda"))
            if ebitda_dec is not None:
                company.ebitda_usd = ebitda_dec
                fields_to_update.append("ebitda_usd")

            # CAPITAL REQUIRED → capital_required (this field exists)
            capital_dec = _to_decimal(extracted.get("capital_required"))
            if capital_dec is not None:
                company.capital_required = capital_dec
                fields_to_update.append("capital_required")

            # EXPECTED VALUE → latest_pmv_musd
            expected_dec = _to_decimal(extracted.get("expected_value"))
            if expected_dec is not None:
                company.latest_pmv_musd = expected_dec
                fields_to_update.append("latest_pmv_musd")

            # Save only fields that had valid data
            if fields_to_update:
                company.save(update_fields=fields_to_update)
        # try:
        #     self._maybe_auto_advance(session.pipeline_item)
        # except Exception:
        #     log.exception("Advance after scoring failed for session %s", getattr(session, "id", None))

        return obj

