from __future__ import annotations

import re
from typing import Dict, Any

import io
from django.template.loader import render_to_string
from django.utils import timezone
from weasyprint import HTML



class ScoringEngine:
    """
    Scores extracted deal signals onto a 0–30 scale.

    - Each metric is scored 1..3.
    - Your WEIGHTS sum to ~100 (%-style).
    - We normalize those weights to a 30-point TARGET_TOTAL.
    - Final total on 0..30 is returned as `score_total_0to30`.
    - Convenience indices also returned (0..1 and 0..100).
    """

    BUCKETS = {
        "Transaction Size": {
            "mapping": [
                (lambda v: isinstance(v, (int, float)) and v < 5e8, 1),
                (lambda v: isinstance(v, (int, float)) and 5e8 <= v <= 1.5e9, 2),
                (lambda v: isinstance(v, (int, float)) and v > 1.5e9, 3),
            ],
            "fallback": {"< $500M": 1, "$500M – 1.5B": 2, "> $1.5B": 3},
        },
        "Capital Required": {"labels": {
            "Only Equity; Big Ask": 1, "Open to Structure": 2, "Cap Flexible; Reasonable Ask": 3
        }},
        "Growth": {"mapping": [
            (lambda v: isinstance(v, (int, float)) and v < 10, 1),
            (lambda v: isinstance(v, (int, float)) and 10 <= v <= 20, 2),
            (lambda v: isinstance(v, (int, float)) and v > 20, 3),
        ]},
        "Profitability": {"labels": {"Negative": 1, "< $50M": 2, "> $50M": 3}},
        "Capital Efficiency": {"labels": {
            "Levered + High Capex": 1, "Decelerating Cap-ex": 2, "Under levered + Decel Cap-ex": 3
        }},
        "Relative Value": {"labels": {"No Support": 1, "At Peers": 2, "Discount to Peers": 3}},
        "Capital Invested": {"labels": {
            "< 20% of Value": 1, "20-30% of Value": 2, "> 30% of Value w/ Big Name": 3
        }},
        "Worthy": {"labels": {
            "Unique story w/o full C-suite": 1, "Lacks differentiation": 2, "Peers, Secular, Easy to Know": 3
        }},
        "Ready": {"labels": {
            "Unaudited, no data room": 1, "Starting to consider": 2, "Team + PCAOB": 3
        }},
        "Eager": {"labels": {"Unclear": 1, "One stakeholder to convince": 2, "Going Public": 3}},
    }

    # Percent-like weights; we'll normalize to 30.
    WEIGHTS = {
        "Transaction Size": 20,
        "Capital Required": 10,
        "Growth": 10,
        "Profitability": 10,
        "Capital Efficiency": 5,
        "Relative Value": 10,
        "Capital Invested": 5,
        "Worthy": 10,
        "Ready": 10,
        "Eager": 10,
    }

    @staticmethod
    def _parse_single_number(s: str) -> float | None:
        """Parse a single value like '500M', '1.5B', '25%', '750000' into a float."""
        s = s.strip()
        if not s:
            return None

        # Remove currency, separators, and percent sign
        s_clean = s.replace("$", "").replace(",", "").replace("%", "").strip()

        # Match [number][optional suffix K/M/B]
        m = re.match(r"^([0-9]*\.?[0-9]+)\s*([kKmMbB])?$", s_clean)
        if m:
            num = float(m.group(1))
            suffix = m.group(2)

            if suffix in ("k", "K"):
                num *= 1e3
            elif suffix in ("m", "M"):
                num *= 1e6
            elif suffix in ("b", "B"):
                num *= 1e9

            return num

        # Fallback: try plain float
        try:
            return float(s_clean)
        except Exception:
            return None

    @classmethod
    def _parse_number_or_range(cls, val: Any) -> float | None:
        """
        Handle:
          - single numbers: 500000000, '500M', '1.5B', '15%'
          - ranges: '< $500M', '$500M – 1.5B', '10-20%'
        Returns a single float (average for ranges) or None.
        """
        if isinstance(val, (int, float)):
            return float(val)

        if not isinstance(val, str):
            return None

        s = val.strip()
        if not s:
            return None

        # Range detection – support both hyphen and en dash
        if "–" in s or "-" in s:
            sep = "–" if "–" in s else "-"
            parts = [p.strip() for p in s.split(sep)]
            nums: list[float] = []

            for p in parts:
                n = cls._parse_single_number(p)
                if n is not None:
                    nums.append(n)

            if nums:
                return sum(nums) / len(nums)
            return None

        # Single value case
        return cls._parse_single_number(s)

    @classmethod
    def _score_transaction_size(cls, val: Any) -> int | None:
        num = cls._parse_number_or_range(val)
        if num is not None:
            for predicate, score in cls.BUCKETS["Transaction Size"]["mapping"]:
                if predicate(num):
                    return score
        if isinstance(val, str) and val in cls.BUCKETS["Transaction Size"]["fallback"]:
            return cls.BUCKETS["Transaction Size"]["fallback"][val]
        return None

    @classmethod
    def _score_by_labels(cls, metric: str, val: Any) -> int | None:
        labels = cls.BUCKETS[metric].get("labels", {})
        if isinstance(val, str) and val in labels:
            return labels[val]
        return None

    @classmethod
    def _score_by_numeric(cls, metric: str, val: Any) -> int | None:
        num = cls._parse_number_or_range(val)
        if num is None:
            return None
        if metric == "Growth":
            for predicate, score in cls.BUCKETS["Growth"]["mapping"]:
                if predicate(num):
                    return score
        return None

    # @classmethod
    # def score(cls, extracted: Dict[str, Any]) -> Dict[str, Any]:
    #     """
    #     Returns:
    #       {
    #         metrics: { <Metric>: {raw, score_1to3, weight_pct, weight_share, weight_on_30, contrib_0to30} },
    #         weights_sum: 30,
    #         score_total_0to30: float,
    #         score_quality_0to1: float,
    #         score_index_0to100: float,
    #         notes: str
    #       }
    #     """
    #     per_metric: Dict[str, Dict[str, Any]] = {}
    #     mapping = {
    #         "transaction_size_usd": "Transaction Size",
    #         "capital_required_profile": "Capital Required",
    #         "growth_rate_pct": "Growth",
    #         "profitability": "Profitability",
    #         "capital_efficiency": "Capital Efficiency",
    #         "relative_value": "Relative Value",
    #         "capital_invested_vs_value": "Capital Invested",
    #         "worthy_differentiation": "Worthy",
    #         "ready_audit": "Ready",
    #         "eager_listing_intent": "Eager",
    #     }
    #
    #     # 1) Compute raw 1..3 scores
    #     for key, metric in mapping.items():
    #         raw = extracted.get(key, "unknown")
    #         score = None
    #         if metric == "Transaction Size":
    #             score = cls._score_transaction_size(raw)
    #         elif metric in ("Capital Required", "Profitability", "Capital Efficiency",
    #                         "Relative Value", "Capital Invested", "Worthy", "Ready", "Eager"):
    #             score = cls._score_by_labels(metric, raw)
    #         elif metric == "Growth":
    #             score = cls._score_by_numeric(metric, raw)
    #
    #         per_metric[metric] = {
    #             "raw": raw,
    #             "score_1to3": score if score is not None else 0,
    #             "weight_pct": cls.WEIGHTS.get(metric, 0),
    #         }
    #
    #     # 2) Normalize to 30-point scale
    #     total_weight_pct = sum(cls.WEIGHTS.values()) or 1
    #     TARGET_TOTAL = 30.0
    #
    #     score_total_0to30 = 0.0
    #     for metric, d in per_metric.items():
    #         weight_share = float(d["weight_pct"]) / float(total_weight_pct)
    #         weight_on_30 = weight_share * TARGET_TOTAL
    #         contrib_0to30 = (d["score_1to3"] / 3.0) * weight_on_30
    #
    #         d["weight_share"] = round(weight_share, 6)
    #         d["weight_on_30"] = round(weight_on_30, 3)
    #         d["contrib_0to30"] = round(contrib_0to30, 3)
    #
    #         score_total_0to30 += contrib_0to30
    #
    #     quality_0to1 = score_total_0to30 / TARGET_TOTAL
    #
    #     return {
    #         "metrics": per_metric,
    #         "weights_sum": TARGET_TOTAL,                      # always 30
    #         "score_total_0to30": round(score_total_0to30, 3), # 0..30
    #         "score_quality_0to1": round(quality_0to1, 4),     # 0..1
    #         "score_index_0to100": round(quality_0to1 * 100, 1),  # 0..100
    #         "notes": extracted.get("notes", ""),
    #     }

    @classmethod
    def score(cls, extracted: Dict[str, Any]) -> Dict[str, Any]:
        """
        Returns:
          {
            metrics: {
              <Metric>: {
                raw,
                score_1to3,
                weight_pct,
                weight_share,
                weight_on_30,
                contrib_0to30,
                is_valid   # NEW: whether this metric was actually scored
              },
              ...
            },
            weights_sum: 30,
            score_total_0to30: float,           # absolute score vs full 30
            score_quality_0to1: float,          # score_total_0to30 / 30
            score_index_0to100: float,          # % vs full 30
            answered_weight_pct: float,         # sum of weights for valid metrics
            missing_weight_pct: float,          # sum of weights for N/A metrics
            coverage_0to1: float,               # answered_weight_pct / total_weight_pct
            score_quality_answered_0to1: float, # quality vs only the answered portion
            notes: str
          }
        """
        per_metric: Dict[str, Dict[str, Any]] = {}
        mapping = {
            "transaction_size_usd": "Transaction Size",
            "capital_required_profile": "Capital Required",
            "growth_rate_pct": "Growth",
            "profitability": "Profitability",
            "capital_efficiency": "Capital Efficiency",
            "relative_value": "Relative Value",
            "capital_invested_vs_value": "Capital Invested",
            "worthy_differentiation": "Worthy",
            "ready_audit": "Ready",
            "eager_listing_intent": "Eager",
        }

        # 1) Compute raw 1..3 scores
        for key, metric in mapping.items():
            raw = extracted.get(key, "unknown")
            score = None
            if metric == "Transaction Size":
                score = cls._score_transaction_size(raw)
            elif metric in ("Capital Required", "Profitability", "Capital Efficiency",
                            "Relative Value", "Capital Invested", "Worthy", "Ready", "Eager"):
                score = cls._score_by_labels(metric, raw)
            elif metric == "Growth":
                score = cls._score_by_numeric(metric, raw)

            is_valid = score is not None  # we distinguish N/A vs scored

            per_metric[metric] = {
                "raw": raw,
                "score_1to3": score if score is not None else 0,
                "weight_pct": cls.WEIGHTS.get(metric, 0),
                "is_valid": is_valid,
            }

        # 2) Normalize to 30-point scale
        total_weight_pct = sum(cls.WEIGHTS.values()) or 1
        TARGET_TOTAL = 30.0

        score_total_0to30 = 0.0
        answered_weight_pct = 0.0
        missing_weight_pct = 0.0

        for metric, d in per_metric.items():
            weight_pct = float(d["weight_pct"])
            if d.get("is_valid") and weight_pct > 0:
                answered_weight_pct += weight_pct
            else:
                missing_weight_pct += weight_pct

            weight_share = weight_pct / float(total_weight_pct)
            weight_on_30 = weight_share * TARGET_TOTAL
            contrib_0to30 = (d["score_1to3"] / 3.0) * weight_on_30

            d["weight_share"] = round(weight_share, 6)
            d["weight_on_30"] = round(weight_on_30, 3)
            d["contrib_0to30"] = round(contrib_0to30, 3)

            score_total_0to30 += contrib_0to30

        # Quality vs full 30
        quality_full_0to1 = score_total_0to30 / TARGET_TOTAL

        # Coverage = how much of total weight was actually answered
        coverage_0to1 = answered_weight_pct / float(total_weight_pct) if total_weight_pct else 0.0

        # Quality vs only answered portion (i.e. "0.62 / 0.8" → 0.62 / 0.8 ≈ 0.775)
        if coverage_0to1 > 0:
            quality_answered_0to1 = min(quality_full_0to1 / coverage_0to1, 1.0)
        else:
            quality_answered_0to1 = 0.0

        return {
            "metrics": per_metric,
            "weights_sum": TARGET_TOTAL,                          # always 30
            "score_total_0to30": round(score_total_0to30, 3),     # 0..30
            "score_quality_0to1": round(quality_full_0to1, 4),    # vs full 30 (e.g. 0.62)
            "score_index_0to100": round(quality_full_0to1 * 100, 1),

            "answered_weight_pct": round(answered_weight_pct, 2),
            "missing_weight_pct": round(missing_weight_pct, 2),
            "coverage_0to1": round(coverage_0to1, 4),             # e.g. 0.80
            "score_quality_answered_0to1": round(quality_answered_0to1, 4),

            "notes": extracted.get("notes", ""),
        }


def render_scorecard_pdf_bytes(score, platform_name: str) -> bytes:
    html = render_to_string(
        "company_pipeline/scorecard_pdf.html",
        {
            "score": score,
            "platform_name": platform_name,
            "generated_at": timezone.now().strftime("%Y-%m-%d %H:%M:%S"),
        },
    )
    buf = io.BytesIO()
    HTML(string=html, base_url="/").write_pdf(buf)
    return buf.getvalue()

