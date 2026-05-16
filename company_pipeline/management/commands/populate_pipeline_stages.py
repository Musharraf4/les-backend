# company_pipeline/management/commands/populate_stage_templates.py
from __future__ import annotations

import json
from typing import Dict, Any, List

from django.core.management.base import BaseCommand
from django.db import transaction

from company_pipeline.models import StageTemplate, StepTemplate


# ========= Canonical definitions (edit safely and rerun with --update) =========
# Only fields present on your models are used: code, default_name, default_order, next_code, default_config.
# We KEEP your existing stage codes exactly as-is.
STAGE_DEFINITIONS: List[Dict[str, Any]] = [
    {
        "code": "data_validation",
        "default_name": "Data Validation",
        "default_order": 1,
        "next_code": "email_outreach",
        "default_config": {},
        "steps": [],   # no sub-stages here
    },
    {
        "code": "email_outreach",
        "default_name": "Email Outreach",
        "default_order": 2,
        "next_code": "ai_call_initiated",
        "default_config": {},
        # Sub-stages (steps) mapped to your email_status lifecycle
        "steps": [
            {"code": "queued",     "default_name": "Queued",     "order": 1},
            {"code": "processed",  "default_name": "Processed",  "order": 2},
            {"code": "delivered",  "default_name": "Delivered",  "order": 3},
            {"code": "bounced",    "default_name": "Bounced",    "order": 4},
            # If you later track these, just uncomment and re-run with --update:
            # {"code": "opened",     "default_name": "Opened",     "order": 5},
            # {"code": "clicked",    "default_name": "Clicked",    "order": 6},
        ],
    },
    {
        "code": "ai_call_initiated",  # keep existing stage code; add sub-stages under it
        "default_name": "AI Call Initiated",
        "default_order": 3,
        "next_code": "ai_analysis",
        "default_config": {},
        "steps": [
            {"code": "initiated",    "default_name": "Initiated",    "order": 1},
            {"code": "in_progress",  "default_name": "In Progress",  "order": 2},
            {"code": "ended",        "default_name": "Ended",        "order": 3},
        ],
    },
    {
        "code": "ai_analysis",
        "default_name": "AI Analysis",
        "default_order": 4,
        "next_code": "human_review",
        "default_config": {},
        "steps": [],
    },
    {
        "code": "human_review",
        "default_name": "Human Review",
        "default_order": 5,
        "next_code": None,
        "default_config": {},
        "steps": [],
    },
]
# ==============================================================================


class Command(BaseCommand):
    help = (
        "Populate StageTemplate and StepTemplate with canonical stages & sub-stages.\n"
        "Idempotent. Use --update to sync names/orders/next_code/default_config.\n"
        "Use --reset to purge then recreate. Use --dry-run to preview.\n"
        "Use --prune-extra to delete templates not present in STAGE_DEFINITIONS."
    )

    def add_arguments(self, parser):
        parser.add_argument(
            "--update",
            action="store_true",
            help="Update default_name/default_order/next_code/default_config for stages, and step names/orders.",
        )
        parser.add_argument(
            "--reset",
            action="store_true",
            help="Delete ALL existing StageTemplate and StepTemplate rows, then recreate from defaults.",
        )
        parser.add_argument(
            "--dry-run",
            action="store_true",
            help="Show what would change without writing to the database.",
        )
        parser.add_argument(
            "--prune-extra",
            action="store_true",
            help="Delete Stage/Step templates whose codes are not present in STAGE_DEFINITIONS.",
        )

    @transaction.atomic
    def handle(self, *args, **opts):
        do_update = bool(opts.get("update"))
        do_reset = bool(opts.get("reset"))
        dry = bool(opts.get("dry_run"))
        prune_extra = bool(opts.get("prune_extra"))

        # ---------------- Reset (optional) ----------------
        if do_reset:
            step_count = StepTemplate.objects.count()
            stage_count = StageTemplate.objects.count()
            if dry:
                self.stdout.write(f"[dry-run] Would delete {step_count} StepTemplate rows")
                self.stdout.write(f"[dry-run] Would delete {stage_count} StageTemplate rows")
            else:
                StepTemplate.objects.all().delete()
                StageTemplate.objects.all().delete()
                self.stdout.write(self.style.WARNING(f"Deleted {step_count} StepTemplate rows"))
                self.stdout.write(self.style.WARNING(f"Deleted {stage_count} StageTemplate rows"))

        # ---------------- Normalize & validate input ----------------
        defs_by_stage_code: Dict[str, Dict[str, Any]] = {}
        for d in STAGE_DEFINITIONS:
            d = dict(d)
            code = d.get("code")
            if not code:
                raise ValueError("Every stage must include a non-empty 'code'.")

            d.setdefault("default_name", code.replace("_", " ").title())
            d.setdefault("default_order", 999)
            d.setdefault("next_code", None)
            cfg = d.get("default_config", {}) or {}
            if not isinstance(cfg, dict):
                raise ValueError(f"default_config for stage={code!r} must be a dict")
            d["default_config"] = cfg

            steps = d.get("steps", []) or []
            norm_steps = []
            used_step_codes = set()
            for s in steps:
                s = dict(s)
                s_code = s.get("code")
                if not s_code:
                    raise ValueError(f"Stage {code!r}: each step must include a non-empty 'code'.")
                if s_code in used_step_codes:
                    raise ValueError(f"Stage {code!r}: duplicate step code {s_code!r}.")
                used_step_codes.add(s_code)

                s.setdefault("default_name", s_code.replace("_", " ").title())
                try:
                    s["order"] = int(s.get("order", 999))
                except (TypeError, ValueError):
                    s["order"] = 999
                norm_steps.append(s)
            d["steps"] = sorted(norm_steps, key=lambda x: x["order"])
            defs_by_stage_code[code] = d

        # ---------------- Index existing ----------------
        existing_stages: Dict[str, StageTemplate] = {st.code: st for st in StageTemplate.objects.all()}
        created_stages = updated_stages = unchanged_stages = 0
        created_steps = updated_steps = unchanged_steps = 0

        # ---------------- Create/Update STAGES ----------------
        for code, d in defs_by_stage_code.items():
            stage = existing_stages.get(code)
            if stage is None:
                created_stages += 1
                if dry:
                    self.stdout.write(self.style.SUCCESS(
                        f"[dry-run] Would create StageTemplate: {code!r} "
                        f"(name={d['default_name']!r}, order={d['default_order']}, "
                        f"next_code={d['next_code']!r}, default_config={json.dumps(d['default_config'])})"
                    ))
                else:
                    stage = StageTemplate.objects.create(
                        code=code,
                        default_name=d["default_name"],
                        default_order=d["default_order"],
                        next_code=d["next_code"],
                        default_config=d["default_config"],
                    )
                    existing_stages[code] = stage
                    self.stdout.write(self.style.SUCCESS(f"Created StageTemplate: {code!r}"))
            else:
                if not do_update:
                    unchanged_stages += 1
                else:
                    changes = {}
                    if stage.default_name != d["default_name"]:
                        changes["default_name"] = d["default_name"]
                    if stage.default_order != d["default_order"]:
                        changes["default_order"] = d["default_order"]
                    if stage.next_code != d["next_code"]:
                        changes["next_code"] = d["next_code"]
                    if json.dumps(stage.default_config, sort_keys=True) != json.dumps(d["default_config"], sort_keys=True):
                        changes["default_config"] = d["default_config"]

                    if changes:
                        updated_stages += 1
                        if dry:
                            self.stdout.write(self.style.WARNING(f"[dry-run] Would update StageTemplate {code!r}: {changes}"))
                        else:
                            for k, v in changes.items():
                                setattr(stage, k, v)
                            stage.save(update_fields=list(changes.keys()))
                            self.stdout.write(self.style.WARNING(f"Updated StageTemplate: {code!r} -> {list(changes.keys())}"))
                    else:
                        unchanged_stages += 1

        # ---------------- Create/Update STEPS ----------------
        stage_objs: Dict[str, StageTemplate] = {st.code: st for st in StageTemplate.objects.all()}

        # Index existing steps by (stage_code, step_code)
        existing_steps_by_pair: Dict[tuple[str, str], StepTemplate] = {}
        for st in StepTemplate.objects.select_related("stage_template"):
            key = (st.stage_template.code, st.code)
            existing_steps_by_pair[key] = st

        for stage_code, d in defs_by_stage_code.items():
            stage_obj = stage_objs[stage_code]
            for s in d["steps"]:
                key = (stage_code, s["code"])
                step_obj = existing_steps_by_pair.get(key)
                if step_obj is None:
                    created_steps += 1
                    if dry:
                        self.stdout.write(self.style.SUCCESS(
                            f"[dry-run] Would create StepTemplate: {stage_code}.{s['code']} "
                            f"(name={s['default_name']!r}, order={s['order']})"
                        ))
                    else:
                        step_obj = StepTemplate.objects.create(
                            stage_template=stage_obj,
                            code=s["code"],
                            default_name=s["default_name"],
                            order=s["order"],
                        )
                        existing_steps_by_pair[key] = step_obj
                        self.stdout.write(self.style.SUCCESS(f"Created StepTemplate: {stage_code}.{s['code']}"))
                else:
                    if not do_update:
                        unchanged_steps += 1
                    else:
                        changes = {}
                        if step_obj.default_name != s["default_name"]:
                            changes["default_name"] = s["default_name"]
                        if step_obj.order != s["order"]:
                            changes["order"] = s["order"]
                        if changes:
                            updated_steps += 1
                            if dry:
                                self.stdout.write(self.style.WARNING(
                                    f"[dry-run] Would update StepTemplate {stage_code}.{s['code']}: {changes}"
                                ))
                            else:
                                for k, v in changes.items():
                                    setattr(step_obj, k, v)
                                step_obj.save(update_fields=list(changes.keys()))
                                self.stdout.write(self.style.WARNING(
                                    f"Updated StepTemplate: {stage_code}.{s['code']} -> {list(changes.keys())}"
                                ))
                        else:
                            unchanged_steps += 1

        # ---------------- Prune extra (optional) ----------------
        if prune_extra:
            keep_stage_codes = set(defs_by_stage_code.keys())
            extra_stages = list(StageTemplate.objects.exclude(code__in=keep_stage_codes))

            # Steps to keep are those whose (stage_code, step_code) appear in definitions
            keep_pairs = {(sc, s["code"]) for sc, d in defs_by_stage_code.items() for s in d["steps"]}
            extra_steps = []
            for st in StepTemplate.objects.select_related("stage_template"):
                pair = (st.stage_template.code, st.code)
                if pair not in keep_pairs:
                    extra_steps.append(st)

            if extra_steps:
                if dry:
                    self.stdout.write(f"[dry-run] Would delete extra StepTemplates: "
                                      f"{[f'{s.stage_template.code}.{s.code}' for s in extra_steps]}")
                else:
                    n = len(extra_steps)
                    StepTemplate.objects.filter(id__in=[s.id for s in extra_steps]).delete()
                    self.stdout.write(self.style.WARNING(f"Deleted {n} extra StepTemplate(s)"))

            if extra_stages:
                if dry:
                    self.stdout.write(f"[dry-run] Would delete extra StageTemplates: {[s.code for s in extra_stages]}")
                else:
                    n = len(extra_stages)
                    StageTemplate.objects.filter(id__in=[s.id for s in extra_stages]).delete()
                    self.stdout.write(self.style.WARNING(f"Deleted {n} extra StageTemplate(s)"))

        # ---------------- Summary ----------------
        self.stdout.write(self.style.SUCCESS(
            "Done. "
            f"stages: created={created_stages}, updated={updated_stages}, unchanged={unchanged_stages}; "
            f"steps: created={created_steps}, updated={updated_steps}, unchanged={unchanged_steps}; "
            f"reset={'yes' if do_reset else 'no'}, dry_run={'yes' if dry else 'no'}, prune_extra={'yes' if prune_extra else 'no'}"
        ))

        # Ensure no DB changes on dry-run
        if dry:
            raise transaction.TransactionManagementError("Dry-run complete: rolling back (expected).")
