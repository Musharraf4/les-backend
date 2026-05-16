# company_pipeline/utils/extraction.py
from __future__ import annotations
import json
from typing import Dict, Any
from openai import OpenAI
from django.conf import settings


class OpenAITranscriptExtractor:
    """
    Enhanced extractor for scoring + analyst narrative text.

    Extracts:
      • Structured numeric/label fields (existing scoring keys)
      • Narrative summaries (overview, thesis, risks, differentiation, etc.)
      • Nested `cim_fields` block (structured company profile data)
    """

    SYSTEM = (
        "You are an investment analyst for McKinley Acquisition Corp. "
        "Read the call transcript carefully and extract both factual deal metrics and "
        "concise narrative summaries suitable for a one-page analyst scorecard.\n\n"
        "STRICT OUTPUT RULES:\n"
        "- All narrative fields must be VERY concise.\n"
        "- MAXIMUM 60 WORDS per narrative field unless otherwise stated.\n"
        "- Keep text compact, single-paragraph, and non-repetitive.\n"
        "- Do not add explanations, filler, or repeated clauses.\n"
        "- For missing or unclear information, return 'unknown'.\n"
        "- Use exact label vocabulary where given.\n"
        "- For numeric fields 'sales', 'ebitda', 'expected_value', and 'capital_required', "
        "  ALWAYS return absolute US dollar amounts with no units or suffixes. "
        "  Convert phrases like '1.7 billion' → 1700000000, '250 million' → 250000000.just for these values :'sales', 'ebitda', 'expected_value', and 'capital_required'\n"
        "- Do NOT return scaled values like 1.7 or 0.25 for billion-scale amounts; always expand fully.\n"
        "- Return ONLY valid JSON. No markdown, no commentary."
    )

    USER_TMPL = """Transcript:
    {transcript}

    Return strict JSON with keys exactly as follows (no commentary, no markdown).
    IMPORTANT NUMERIC RULES:
    - For 'sales', 'ebitda', 'expected_value', and 'capital_required':
      - Return ABSOLUTE US DOLLAR AMOUNTS as plain numbers, no units.
      - Example: '1.7 billion' → 1700000000, '250 million' → 250000000.
      - Do NOT return '1.7B', '1.7', '0.25', or any value with K/M/B.\n

    {{
      "transaction_size_usd": "number|range|'< $500M'|'$500M – 1.5B'|'> $1.5B'|unknown",
      "capital_required_profile": "Only Equity; Big Ask | Open to Structure | Cap Flexible; Reasonable Ask | unknown",
      "growth_rate_pct": "number|range|unknown",
      "profitability": "Negative | < $50M | > $50M | unknown",
      "capital_efficiency": "Levered + High Capex | Decelerating Cap-ex | Under levered + Decel Cap-ex | unknown",
      "relative_value": "No Support | At Peers | Discount to Peers | unknown",
      "capital_invested_vs_value": "< 20% of Value | 20-30% of Value | > 30% of Value w/ Big Name | unknown",
      "worthy_differentiation": "Unique story w/o full C-suite | Lacks differentiation | Peers, Secular, Easy to Know | unknown",
      "ready_audit": "Unaudited, no data room | Starting to consider | Team + PCAOB | unknown",
      "eager_listing_intent": "Unclear | One stakeholder to convince | Going Public | unknown",
      "notes": "short bullet rationales per metric",

      "sales": "absolute USD number or 'unknown' (e.g., 1700000000 for '1.7 billion')",
      "expected_value": "absolute USD number or 'unknown'",
      "capital_required": "absolute USD number or 'unknown'",
      "ebitda": "absolute USD number or 'unknown'",

      "current_metrics": "string|unknown",
      "comparable_analysis": "string|unknown",
      "leadership_experience": "string|unknown",
      "investment_risks": "string|unknown",
      "business_overview": "string|unknown",
      "investment_outlook": "string|unknown",
      "investment_thesis": "string|unknown",
      "competitive_differentiation": "string|unknown",
      "valuation_implication": "string|unknown",

      "cim_fields": {{
        "company_snapshot": {{
          "at_a_glance_name": "string|unknown",
          "at_a_glance_location": "string|unknown",
          "at_a_glance_stage": "string|unknown",
          "founding_year": "string|number|unknown",
          "team_size": "string|number|unknown",
          "key_regions_subsidiaries": "string|unknown",
          "legal_domicile": "string|unknown"
        }},
        "big_idea_and_business_model": {{
          "business_description": "string|unknown",
          "customer_segments": "string|unknown",
          "revenue_model_mix": "string|unknown"
        }},
        "products_channels_and_edge": {{
          "products": "string|unknown",
          "channels": "string|unknown",
          "competitive_advantages": "string|unknown",
          "top_products_revenue": "string|unknown",
          "distribution_mix": "string|unknown",
          "core_differentiator": "string|unknown"
        }},
        "market_and_growth": {{
          "industry_growth_drivers": "string|unknown",
          "market_size": "string|unknown",
          "market_share": "string|unknown",
          "growth_cagr_outlook": "string|unknown",
          "growth_initiatives": "string|unknown"
        }},
        "financial_snapshot": {{
          "financials_table": "string|unknown",
          "financial_profile_narrative": "string|unknown",
          "yoy_growth_pct": "string|unknown",
          "revenue_ebitda_history": "string|unknown",
          "margin_drivers": "string|unknown"
        }},
        "capital_efficiency": {{
          "capex_and_fcf_data": "string|unknown",
          "leverage_levels": "string|unknown",
          "capex_pct_revenue": "string|unknown",
          "fcf_trend": "string|unknown"
        }},
        "ownership_and_capitalization": {{
          "ownership": "string|unknown",
          "cap_table": "string|unknown",
          "capital_raised": "string|unknown",
          "investor_names": "string|unknown",
          "latest_valuation": "string|unknown",
          "willingness_to_roll_equity": "string|unknown"
        }},
        "valuation_and_transaction_outlook": {{
          "transaction_size": "string|unknown",
          "valuation": "string|unknown",
          "capital_required": "string|unknown",
          "uses_of_proceeds": "string|unknown",
          "structure_preference": "string|unknown",
          "target_ev": "string|unknown"
        }},
        "operational_strengths_and_challenges": {{
          "competitive_advantages": "string|unknown",
          "risk_factors": "string|unknown",
          "supply_chain": "string|unknown",
          "tech_stack": "string|unknown",
          "mitigants": "string|unknown"
        }},
        "public_company_readiness": {{
          "governance": "string|unknown",
          "audit_status": "string|unknown",
          "auditor_standards": "string|unknown",
          "erp_reporting_systems": "string|unknown",
          "governance_maturity": "string|unknown"
        }},
        "stakeholder_alignment_and_timing": {{
          "spac_readiness_deal_timing": "string|unknown",
          "board_view": "string|unknown",
          "investor_appetite": "string|unknown",
          "preferred_window_months": "string|unknown"
        }},
        "vision_and_risks": {{
          "spac_worthiness": "string|unknown",
          "forward_outlook": "string|unknown",
          "risks": "string|unknown",
          "top_risk_factors": "string|unknown",
          "mitigations": "string|unknown",
          "goals_12_24_months": "string|unknown"
        }}
      }}
    }}
    """


    KEYS = [
        "transaction_size_usd",
        "capital_required_profile",
        "growth_rate_pct",
        "profitability",
        "capital_efficiency",
        "relative_value",
        "capital_invested_vs_value",
        "worthy_differentiation",
        "ready_audit",
        "eager_listing_intent",
        "notes",
        "sales",
        "ebitda",
        "expected_value",
        "capital_required",
        "current_metrics",
        "comparable_analysis",
        "leadership_experience",
        "investment_risks",
        "business_overview",
        "investment_outlook",
        "investment_thesis",
        "competitive_differentiation",
        "valuation_implication",
        "cim_fields",
    ]

    def __init__(self, model: str = "gpt-4.1-mini"):
        self.client = OpenAI(api_key=settings.OPENAI_API_KEY)
        self.model = model

    @staticmethod
    def _safe_json(content: str) -> Dict[str, Any]:
        try:
            obj = json.loads(content)
            if isinstance(obj, dict):
                return obj
        except Exception:
            pass
        return {}

    def extract(self, transcript_text: str) -> Dict[str, Any]:
        """Send transcript → OpenAI → return normalized JSON dict."""
        user = self.USER_TMPL.format(transcript=transcript_text)
        resp = self.client.chat.completions.create(
            model=self.model,
            temperature=0.0,
            response_format={"type": "json_object"},
            messages=[
                {"role": "system", "content": self.SYSTEM},
                {"role": "user", "content": user},
            ],
        )
        content = resp.choices[0].message.content or "{}"
        data = self._safe_json(content)

        # Ensure all expected keys exist
        for k in self.KEYS:
            if k not in data:
                data[k] = {} if k == "cim_fields" else "unknown"

        # Guarantee cim_fields is a dict
        if not isinstance(data.get("cim_fields"), dict):
            data["cim_fields"] = {}

        return data

