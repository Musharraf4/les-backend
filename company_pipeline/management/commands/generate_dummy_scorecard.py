# company_pipeline/management/commands/generate_dummy_docx.py

import os

from django.core.management.base import BaseCommand
from django.utils import timezone

from company_pipeline.tasks import render_scorecard_docx_bytes
from company_pipeline.utils.scoring_engine import ScoringEngine  # <-- adjust path if needed


class DummyCompany:
    def __init__(self, data: dict):
        self.name = data.get("name")
        self.target_name = data.get("target_name")


class DummyScore:
    """
    Tiny adapter so our dummy dict looks like the real CompanyCallScore
    for the DOCX renderer (attributes instead of plain dict).
    """

    def __init__(self, data: dict):
        self.id = data.get("id")
        self.company = DummyCompany(data.get("company", {}))

        self.sales = data.get("sales")
        self.expected_value = data.get("expected_value")
        self.capital_required = data.get("capital_required")

        self.score_quality_0to1 = data.get("score_quality_0to1", 0.0)
        self.coverage_0to1 = data.get("coverage_0to1", 1.0)
        self.score_index_0to100 = data.get("score_index_0to100", 0)
        self.weights_sum = data.get("weights_sum")
        self.weighted_sum = data.get("weighted_sum")
        self.created_at = data.get("created_at")

        # what the DOCX layout really cares about
        self.extracted = data.get("extracted", {}) or {}
        self.metrics = data.get("metrics", {}) or {}


class Command(BaseCommand):
    help = (
        "Generate a dummy SPAC Scorecard DOCX using the current scorecard "
        "layout for testing."
    )

    def handle(self, *args, **options):
        # ---------- Base dummy dataset matching Silverline Robotics example ----------
        score_data = {
            "id": "test-score-silverline-001",
            "company": {
                "name": "Silverline Robotics",
                "target_name": "Silverline Robotics",
            },
            # Optional financial-ish placeholders
            "sales": None,
            "expected_value": None,
            "capital_required": "Targeting $800M capital raise",
            # these will be overwritten once we compute with ScoringEngine
            "score_quality_0to1": 0.0,
            "coverage_0to1": 1.0,
            "score_index_0to100": 0.0,
            "weights_sum": 30,
            "weighted_sum": None,
            "created_at": timezone.now().strftime("%Y-%m-%d %H:%M:%S"),

            "extracted": {
                "business_overview": (
                    "Founded 2019, headquartered Austin TX, operating US, EU, LATAM; "
                    "team size 85; one subsidiary BrowseAge; serves mid-market enterprises; "
                    "product Air Automation Platform SaaS; revenue from sales and usage fees."
                    "Founded 2019, headquartered Austin TX, operating US, EU, LATAM; "
                    "team size 85; one subsidiary BrowseAge; serves mid-market enterprises; "
                    "product Air Automation Platform SaaS; revenue from sales and usage fees."
                ),
                "investment_outlook": (
                    "Targeting $800M capital raise for market, R&D, global expansion; "
                    "valuation range $1.45B-$1.6B; transaction size $1.5B-$1.7B; flexible "
                    "transaction structure; prefers operational, tech-focused, long-term partners."
                    "Targeting $800M capital raise for market, R&D, global expansion; "
                    "valuation range $1.45B-$1.6B; transaction size $1.5B-$1.7B; flexible "

                ),
                "investment_thesis": (
                    "Targeting $800M capital raise for market, R&D, global expansion; "
                    "valuation range $1.45B-$1.6B; transaction size $1.5B-$1.7B; flexible "
                    "transaction structure; prefers operational, tech-focused, long-term partners."
                    "Targeting $800M capital raise for market, R&D, global expansion; "
                    "valuation range $1.45B-$1.6B; transaction size $1.5B-$1.7B; flexible "

                ),
                "competitive_differentiation": (
                    "No unique IP or technology; competitive advantages include strong "
                    "infrastructure and fast deployment cycles; challenges in scaling onboarding "
                    "and latency tuning."
                    "No unique IP or technology; competitive advantages include strong "

                ),
                "valuation_implication": (
                    "Recent funding at $260M valuation Q4 2023; current valuation believed "
                    "$1.45B-$1.6B; market could support $1.55B-$1.75B EV; investors supportive of "
                    "equity roll; capital raise planned to fuel growth."
                    "Recent funding at $260M valuation Q4 2023; current valuation believed "
                    "No unique technology or IP; latency tuning issues at high workloads; "
                    "scaling onboarding for large clients; mitigated by auto-scaling "
                    "infrastructure and standardized onboarding."


                ),
                "current_metrics": (
                    "Revenue $42M last year, $32M YTD; EBITDA positive $6M; 48% YoY growth; "
                    "margins expanding due to automation and cost reduction; low capex at 4% of "
                    "revenue; minimal leverage $3M; free cash flow positive last 3 quarters."
                    "Revenue $42M last year, $32M YTD; EBITDA positive $6M; 48% YoY growth; "
                    "margins expanding due to automation and cost reduction; low capex at 4% of "
                    "No unique technology or IP; latency tuning issues at high workloads; "
                    "scaling onboarding for large clients; mitigated by auto-scaling "
                    "infrastructure and standardized onboarding."
                    "Targeting $800M capital raise for market, R&D, global expansion; "


                ),
                "comparable_analysis": "unknown",
                "leadership_experience": (
                    "Founder and CEO with 12 years in AI automation and enterprise software."
                    "Targeting $800M capital raise for market, R&D, global expansion; "
                    "valuation range $1.45B-$1.6B; transaction size $1.5B-$1.7B; flexible "
                    "No unique technology or IP; latency tuning issues at high workloads; "
                    "scaling onboarding for large clients; mitigated by auto-scaling "
                    "infrastructure and standardized onboarding."

                ),
                "investment_risks": (
                    "No unique technology or IP; latency tuning issues at high workloads; "
                    "scaling onboarding for large clients; mitigated by auto-scaling "
                    "infrastructure and standardized onboarding."
                    "Targeting $800M capital raise for market, R&D, global expansion; "
                    "No unique technology or IP; latency tuning issues at high workloads; "
                    "scaling onboarding for large clients; mitigated by auto-scaling "

                ),
                "cim_fields": {
                    "big_idea_and_business_model": {
                        "business_description": (
                            "Reduces manual operations and inefficiency at scale "
                            "for mid-market enterprises"
                        )
                    }
                },
            },
        }

        # ---------- Let ScoringEngine compute metrics & category contributions ----------
        # These mirror the real fields you send into ScoringEngine in production.
        raw_for_scoring = {
            "transaction_size_usd": "$300M – 450M",
            "capital_required_profile": "Cap Flexible; Reasonable Ask",
            "growth_rate_pct": 54,
            "profitability": "> $50M",
            "capital_efficiency": "Under levered + Decel Cap-ex",
            "relative_value": "At Peers",
            "capital_invested_vs_value": "< 20% of Value",
            "worthy_differentiation": "Unique story w/o full C-suite",
            "ready_audit": "Team + PCAOB",
            "eager_listing_intent": "Going Public",
            "notes": "Dummy scorecard for Silverline Robotics",
        }

        scored = ScoringEngine.score(raw_for_scoring)

        # copy scoring outputs into score_data so DummyScore exposes them
        score_data["metrics"] = scored["metrics"]
        score_data["score_quality_0to1"] = scored["score_quality_0to1"]
        score_data["coverage_0to1"] = scored.get("coverage_0to1", 1.0)
        score_data["score_index_0to100"] = scored["score_index_0to100"]
        score_data["weights_sum"] = scored["weights_sum"]
        score_data["weighted_sum"] = scored["score_total_0to30"]

        # ---------- Build DummyScore + render DOCX ----------
        platform_name = "McKinelyCorp"  # footer label only
        dummy_score = DummyScore(score_data)

        self.stdout.write("Rendering Silverline Robotics dummy DOCX…")
        docx_bytes = render_scorecard_docx_bytes(dummy_score, platform_name)

        output_path = os.path.join(os.getcwd(), "dummy_scorecard_silverline.docx")
        with open(output_path, "wb") as f:
            f.write(docx_bytes)

        self.stdout.write(
            self.style.SUCCESS("✅ Silverline Robotics dummy DOCX generated successfully!")
        )
        self.stdout.write(self.style.SUCCESS(f"📄 Location: {output_path}"))
