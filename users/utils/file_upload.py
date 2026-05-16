## users/utils/file_upload.py
from __future__ import annotations

import csv
import io
from datetime import datetime
from decimal import Decimal, InvalidOperation
from typing import Dict, List, Optional, Tuple

from django.core.files.base import ContentFile
from django.db import connection
from django.utils import timezone

from users.constants.company_headers import FIELD_MAP, ORIGINAL_HEADERS
from users.models.company import Company


# ==============================================================================
# Constants
# ==============================================================================
IMMUTABLE_FIELDS_CONST = {"target_name", "email"}  # Identity fields (never overwritten by merge)
COMPANY_FIELDS_CONST = list(FIELD_MAP.values())
MERGEABLE_FIELDS_CONST = tuple(f for f in COMPANY_FIELDS_CONST if f not in IMMUTABLE_FIELDS_CONST)


# ==============================================================================
# Helpers
# ==============================================================================
def _is_blank(value) -> bool:
    """True if value is None or empty/whitespace string."""
    return value is None or (isinstance(value, str) and value.strip() == "")


def _normalized_key(target_name: Optional[str], email: Optional[str]) -> Optional[Tuple[str, str]]:
    """
    Normalized identity key based on (target_name, email).
    If you need case-insensitive matching later, transform here (e.g., .lower()) and add appropriate DB indexes.
    """
    tn = (target_name or "").strip()
    em = (email or "").strip()
    return (tn, em) if tn and em else None


# ==============================================================================
# Ingestor
# ==============================================================================
class CompanyIngestor:
    """
    Ingestion with **no de-dupe on rows**:

    - rows: ALWAYS create new Company records (duplicates allowed).
    - top-level merge: UPDATE existing records only (never creates).
    - per-row row["merge"]: fills blanks for the new row snapshot only (does not touch DB).
    """

    MAX_ROWS = 5_000

    # Model field policies
    IMMUTABLE_FIELDS = IMMUTABLE_FIELDS_CONST
    COMPANY_FIELDS = COMPANY_FIELDS_CONST
    MERGEABLE_FIELDS = MERGEABLE_FIELDS_CONST

    # Fields required for is_validated=True
    REQUIRED_FOR_VALIDATION = {"website", "email", "target_name", "industry"}

    # Keys to ignore from preview payload
    IGNORE_KEYS = {"__is_validated", "row_index"}

    def __init__(self) -> None:
        # Top-level merge index: {(target_name, email): merge_row_dict}
        self._merge_index: Dict[Tuple[str, str], dict] = {}

    # ------------------------------------------------------------------------------
    # Public API
    # ------------------------------------------------------------------------------
    def set_merge_index(self, merge_rows: Optional[List[dict]]) -> None:
        """Build lookup for top-level 'merge' array (used only for DB updates)."""
        self._merge_index = {}
        if not merge_rows:
            return
        for raw in merge_rows:
            if not isinstance(raw, dict):
                continue
            key = _normalized_key(raw.get("target_name"), raw.get("email"))
            if key:
                self._merge_index[key] = raw

    def build_content_file(self, filename: str, rows: List[dict]) -> ContentFile:
        """Return CSV/XLSX ContentFile preserving original header order for download/debugging."""
        filename = (filename or "").strip()
        if filename.lower().endswith(".xlsx"):
            return self._rows_to_xlsx_content(rows, filename)
        if filename.lower().endswith(".csv"):
            return self._rows_to_csv_content(rows, filename)
        # Default to CSV with a timestamped name if no/unknown extension
        return self._rows_to_csv_content(
            rows,
            (filename + ".csv") if filename else f"companies_{timezone.now().strftime('%Y%m%d_%H%M%S')}.csv",
        )

    def optimal_batch_size(self) -> int:
        """
        Compute a safe bulk batch size based on DB parameter limits.
        Heuristic: pk + fks (approx) + model fields + safety.
        """
        cols_per_row = 2 + len(self.COMPANY_FIELDS) + 1
        vendor = getattr(connection, "vendor", None)
        max_params = 65535 if vendor == "postgresql" else getattr(
            connection.features, "max_query_params", None
        ) or 65535
        raw = max_params // max(cols_per_row, 1)
        return max(500, min(self.MAX_ROWS, raw - 1))

    def bulk_insert_companies(
        self,
        rows: List[dict],
        file_instance,
        user,
        batch_size: Optional[int] = None,
    ) -> int:
        """
        Behavior:
          • rows: always CREATE new Company records (no de-duplication, duplicates allowed).
          • top-level merge: UPDATE existing records only (never creates).
          • row['merge']: fills blanks only for the new row being created.

        Returns:
          created_count: count of newly created Company rows (from 'rows' only).
        """
        batch = batch_size or self.optimal_batch_size()
        allowed = set(self.COMPANY_FIELDS)

        # 1) Prepare incoming rows for CREATE (apply only row-level overlay)
        prepared_rows: List[Tuple[Optional[Tuple[str, str]], dict, dict, bool]] = []
        for raw in (rows or [])[: self.MAX_ROWS]:
            snap = self._apply_row_merge_overlay(raw or {})
            core, extra = self._normalize_one(snap, allowed)
            key = _normalized_key(core.get("target_name"), core.get("email"))
            is_valid = self._row_is_valid(core)
            prepared_rows.append((key, core, extra, is_valid))

        # 2) Prepare top-level merge (UPDATE-ONLY)
        merge_prepared: List[Tuple[Optional[Tuple[str, str]], dict, dict]] = []
        for raw in (self._merge_index or {}).values():
            core, extra = self._normalize_one(dict(raw or {}), allowed)
            key = _normalized_key(core.get("target_name"), core.get("email"))
            merge_prepared.append((key, core, extra))

        # 3) CREATE all rows (no de-duplication)
        to_create: List[Company] = []
        created = 0
        for _key, core, extra, is_valid in prepared_rows:
            to_create.append(
                Company(
                    file=file_instance,
                    user=user,
                    is_validated=is_valid,
                    extra_data=extra,
                    **core,
                )
            )
            created += 1
            if len(to_create) >= batch:
                Company.objects.bulk_create(to_create, batch_size=batch)
                to_create.clear()
        if to_create:
            Company.objects.bulk_create(to_create, batch_size=batch)

        # 4) UPDATE existing records from top-level merge
        existing_map: Dict[Tuple[str, str], List[Company]] = {}
        merge_keys = [k for (k, *_rest) in merge_prepared if k]
        if merge_keys:
            emails = list({em for (_tn, em) in merge_keys})
            qs = Company.objects.filter(email__in=emails).only(
                "id",
                "target_name",
                "email",
                "extra_data",
                "is_validated",
                *self.MERGEABLE_FIELDS,
            )
            for c in qs:
                key = _normalized_key(c.target_name, c.email)
                if key:
                    existing_map.setdefault(key, []).append(c)

        to_update: List[Company] = []
        for key, core, extra in merge_prepared:
            if not key:
                continue
            matches = existing_map.get(key, [])
            if not matches:
                # Merge never creates
                continue

            for obj in matches:
                changed = False

                # Overwrite mergeable model fields with non-blank incoming values
                for f in self.MERGEABLE_FIELDS:
                    incoming_val = core.get(f)
                    if not _is_blank(incoming_val) and getattr(obj, f) != incoming_val:
                        setattr(obj, f, incoming_val)
                        changed = True

                # Merge extra_data (incoming non-blank overwrites per key)
                merged_extra, extra_changed = self._merge_extra_data(obj.extra_data, extra)
                if extra_changed:
                    obj.extra_data = merged_extra
                    changed = True

                # Validation upgrade if now satisfied
                if not obj.is_validated and self._row_is_valid_after_merge(obj, core):
                    obj.is_validated = True
                    changed = True

                if changed:
                    to_update.append(obj)
                    if len(to_update) >= batch:
                        Company.objects.bulk_update(
                            to_update,
                            fields=list(self.MERGEABLE_FIELDS) + ["extra_data", "is_validated"],
                            batch_size=batch,
                        )
                        to_update.clear()

        if to_update:
            Company.objects.bulk_update(
                to_update,
                fields=list(self.MERGEABLE_FIELDS) + ["extra_data", "is_validated"],
                batch_size=batch,
            )

        return created

    # ------------------------------------------------------------------------------
    # Merge helpers
    # ------------------------------------------------------------------------------
    def _apply_row_merge_overlay(self, row: dict) -> dict:
        """
        Apply ONLY per-row `row['merge']` overlay to fill blanks in the row snapshot.
        (Top-level merge is for DB updates only.)
        """
        if not isinstance(row, dict):
            return row or {}
        base = dict(row)  # shallow copy

        overlay = base.pop("merge", None)
        if isinstance(overlay, dict):
            for k, v in overlay.items():
                if _is_blank(base.get(k)) and not _is_blank(v):
                    base[k] = v
        return base

    @staticmethod
    def _merge_extra_data(existing_extra: Optional[dict], incoming_extra: Optional[dict]) -> Tuple[dict, bool]:
        """Return (merged_dict, changed_flag). Incoming non-blank overwrites per key."""
        changed = False
        merged = dict(existing_extra or {})
        for k, v in (incoming_extra or {}).items():
            if _is_blank(v):
                continue
            if merged.get(k) != v:
                merged[k] = v
                changed = True
        return merged, changed

    def _row_is_valid_after_merge(self, existing: Company, incoming_core: dict) -> bool:
        """
        After in-memory overwrites, consider validated if all required fields are now non-blank.
        """
        for f in self.REQUIRED_FOR_VALIDATION:
            ev = getattr(existing, f, None)
            iv = incoming_core.get(f)
            if _is_blank(ev) and _is_blank(iv):
                return False
        return True

    # ------------------------------------------------------------------------------
    # Normalization + parsing
    # ------------------------------------------------------------------------------
    def _row_is_valid(self, data: dict) -> bool:
        """A row is validated only if ALL canonical required fields are present and non-blank."""
        def _has_nonblank(v) -> bool:
            if v is None:
                return False
            if isinstance(v, str):
                return v.strip() != ""
            return True

        return all(_has_nonblank(data.get(f)) for f in self.REQUIRED_FOR_VALIDATION)

    @staticmethod
    def _to_decimal(val):
        if val is None or (isinstance(val, str) and not val.strip()):
            return None
        try:
            s = str(val).replace(",", "").replace("$", "").replace("M", "").strip()
            return Decimal(s)
        except (InvalidOperation, ValueError):
            return None

    @staticmethod
    def _to_percent(val):
        if val is None or (isinstance(val, str) and not val.strip()):
            return None
        try:
            return Decimal(str(val).replace("%", "").strip())
        except (InvalidOperation, ValueError):
            return None

    @staticmethod
    def _to_int(val):
        if val is None or (isinstance(val, str) and not val.strip()):
            return None
        try:
            return int(str(val).replace(",", "").strip())
        except ValueError:
            return None

    def _to_date(self, val):
        if val is None or (isinstance(val, str) and not val.strip()):
            return None
        if hasattr(val, "year") and hasattr(val, "month") and hasattr(val, "day"):
            return getattr(val, "date", lambda: val)()

        # Try common formats
        for fmt in ("%Y-%m-%d", "%d/%m/%Y", "%m/%d/%Y", "%d-%m-%Y", "%d-%b-%Y"):
            try:
                return datetime.strptime(str(val).strip(), fmt).date()
            except Exception:
                pass
        return None

    def _normalize_one(self, row: dict, allowed: set) -> Tuple[dict, dict]:
        """
        Accepts:
          - Original Excel headers (exact keys matched in FIELD_MAP), OR
          - Canonical model-field keys already normalized (e.g., 'target_name', 'website', ...)

        Converts numeric/date types where appropriate. Unmapped columns are kept in `extra`.
        """
        core, extra = {}, {}
        for original_key, value in (row or {}).items():
            if original_key in self.IGNORE_KEYS:
                continue

            mapped = FIELD_MAP.get(original_key)  # original header → model field
            if not mapped and original_key in allowed:
                mapped = original_key  # already a canonical key

            if mapped in allowed:
                # Type conversions by mapped field
                if mapped in {"latest_available_revenue_usd", "ebitda_usd", "latest_pmv_musd", "revenue"}:
                    value = self._to_decimal(value)
                elif mapped in {"revenue_growth_pct", "ebitda_margin_pct"}:
                    value = self._to_percent(value)
                elif mapped in {"sr", "employees"}:
                    value = self._to_int(value)
                elif mapped == "lead_date":
                    value = self._to_date(value)

                if isinstance(value, str):
                    value = value.strip() or None

                core[mapped] = value
            else:
                extra[original_key] = value

        # Ensure every allowed field exists
        for f in allowed:
            core.setdefault(f, None)
        return core, extra

    # ------------------------------------------------------------------------------
    # File builders (CSV/XLSX)
    # ------------------------------------------------------------------------------
    def _rows_to_csv_content(self, rows: List[dict], filename: str) -> ContentFile:
        """Build CSV preserving ORIGINAL_HEADERS order."""
        rows = rows[: self.MAX_ROWS]
        sio = io.StringIO(newline="")
        writer = csv.writer(sio)
        writer.writerow(ORIGINAL_HEADERS)
        for r in rows:
            writer.writerow([r.get(h, "") if r.get(h) is not None else "" for h in ORIGINAL_HEADERS])
        return ContentFile(sio.getvalue().encode("utf-8"), name=filename)

    def _rows_to_xlsx_content(self, rows: List[dict], filename: str) -> ContentFile:
        """Build XLSX preserving ORIGINAL_HEADERS order."""
        try:
            from openpyxl import Workbook
        except ImportError as exc:
            raise RuntimeError("openpyxl is required: pip install openpyxl") from exc

        rows = rows[: self.MAX_ROWS]
        wb = Workbook()
        ws = wb.active
        ws.title = "companies"
        ws.append(ORIGINAL_HEADERS)
        for r in rows:
            ws.append([r.get(h) for h in ORIGINAL_HEADERS])

        import io as _io
        bio = _io.BytesIO()
        wb.save(bio)
        bio.seek(0)
        return ContentFile(bio.read(), name=filename)
