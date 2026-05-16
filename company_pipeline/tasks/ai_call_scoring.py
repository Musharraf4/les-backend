# company_pipeline/tasks/scoring.py
from __future__ import annotations
from celery import shared_task
from company_pipeline.models.ai_calling import AiCallSession
from company_pipeline.utils.scoring_service import CompanyCallScorer


@shared_task(bind=True, autoretry_for=(Exception,), retry_backoff=True, max_retries=5, rate_limit="10/m")
def score_company_call_session_task(self, session_id: str) -> str:
    sess = (AiCallSession.objects
            .select_related("company", "pipeline_item")
            .filter(id=session_id).first())
    if not sess:
        return f"noop: session {session_id} not found"

    scorer = CompanyCallScorer()
    obj = scorer.score_session(sess)
    if obj is None:
        return f"noop: empty transcript {session_id}"
    return f"ok: scored {session_id} → {obj.score_index_0to100}"
