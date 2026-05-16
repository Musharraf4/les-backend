# users/utils/file_parser.py
from __future__ import annotations

import csv
import os
from typing import Dict, List, Any

import pandas as pd
from django.core.files.uploadedfile import InMemoryUploadedFile, TemporaryUploadedFile


# ----------------------------------------------------------------------
# (Optional legacy) quick file reader. Prefer DataPreviewer.build_payload.
# ----------------------------------------------------------------------
def parse_file(uploaded_file, limit=None):
    """
    Reads CSV/XLSX with headers on the first row.
    Used only by legacy code; DataPreviewer is the main path.
    """
    if hasattr(uploaded_file, "name") and uploaded_file.name.endswith(".csv"):
        content = uploaded_file.read().decode("utf-8").splitlines()
        reader = csv.DictReader(content)
        rows = [row for i, row in enumerate(reader) if limit is None or i < limit]
        return rows

    elif hasattr(uploaded_file, "name") and uploaded_file.name.endswith(".xlsx"):
        uploaded_file.seek(0)
        df = pd.read_excel(
            uploaded_file,
            dtype="string",
            engine="openpyxl",
            header=0,                # <- headers are at first row
            nrows=limit if limit else None,
        )
        return df.fillna("").to_dict(orient="records")

    else:
        if isinstance(uploaded_file, str) and os.path.exists(uploaded_file):
            if uploaded_file.lower().endswith(".csv"):
                return pd.read_csv(uploaded_file, dtype="string").fillna("").to_dict(orient="records")
            if uploaded_file.lower().endswith(".xlsx"):
                return pd.read_excel(
                    uploaded_file,
                    dtype="string",
                    engine="openpyxl",
                    header=0,
                ).fillna("").to_dict(orient="records")
        return []


# ======================================================================
#                            DataPreviewer
# ======================================================================
class DataPreviewer:
    """
    Builds a preview payload from an uploaded file or from already-parsed rows.

    Assumptions:
      - Single sheet Excel, real headers at row 1 (header=0).
      - Required fields: website, email, target_name, industry.
      - Duplicates on (target_name, email) — in-file and vs DB.
    """
    MAX_ROWS: int = 5_000  # hard cap

    # Canonical required fields used by your app (per your spec)
    REQUIRED_FIELDS = {"website", "email", "target_name", "industry"}

    # Header aliases to map human headers -> canonical snake_case
    # (Left side compared case-insensitively)
    ALIASES = {
        # Required (exact variants seen in your sheet)
        "target name": "target_name",
        "name": "contact_person",              # "Name" in your sheet is contact person, not target_name
        "website": "website",
        "email": "email",
        "industry": "industry",

        # Non-required but present in your sheet (map to model fields)
        "sr.": "sr",
        "lead date": "lead_date",
        "bucket": "bucket",
        "finder": "finder",
        "contact  designation": "contact_designation",  # note: double space variant in your sample
        "sector": "sector",
        "phone number": "phone",
        "region/country": "hq_location",
        "business overview": "business_overview",
        "latest available revenue ($)": "latest_available_revenue_usd",
        "revenue growth (%)": "revenue_growth_pct",
        "ebitda ($)": "ebitda_usd",
        "ebitda margin (%)": "ebitda_margin_pct",
        "latest pmv ($m)": "latest_pmv_musd",
        "spac readiness": "spac_readiness",
        "partnercap readiness": "partnercap_readiness",
        "intro-act readiness": "introact_readiness",
        "sources/references": "sources_references",
        "comment": "comment",
    }

    def __init__(self, max_rows: int | None = None):
        if max_rows is not None:
            self.MAX_ROWS = max_rows

    # ---------- Public ----------
    def build_payload(self, uploaded_file) -> Dict[str, Any]:
        """
        Parse the first N rows from an uploaded CSV/XLSX and return the preview payload.
        """
        storage_meta = self._inspect_upload_storage(uploaded_file)
        try:
            df = self._read_df_first_n(uploaded_file, self.MAX_ROWS)  # first N only
            df = self._apply_aliases(df)  # normalize headers
            payload = self._payload_from_df(df)
            payload["upload_storage"] = storage_meta
            payload["capped"] = len(df) >= self.MAX_ROWS
            return payload
        finally:
            try:
                uploaded_file.close()
            except Exception:
                pass
            try:
                if isinstance(uploaded_file, TemporaryUploadedFile):
                    os.unlink(uploaded_file.temporary_file_path())
            except Exception:
                pass

    def build_payload_from_rows(self, rows: List[Dict[str, Any]]) -> Dict[str, Any]:
        """
        Re-validate already-parsed rows (e.g., JSON from client) with the same rules.
        """
        rows = list(rows or [])[: self.MAX_ROWS]
        if not rows:
            return {
                "message": "No records found",
                "rows": [],
                "missing_data_rows": [],
                "issues": {},
                "issues_exist": False,
                "processed_rows": 0,
                "columns_seen": [],
                "cap_note": f"Processed up to {self.MAX_ROWS} rows for performance.",
                "capped": False,
                "upload_storage": {"handler": "N/A", "location": "N/A", "size": None, "temp_path": None},
                "duplicates_in_file_count": 0,
                "duplicates_in_file": [],
                "existing_in_system_count": 0,
                "existing_in_system": [],
            }

        df = pd.DataFrame(rows)
        df.columns = df.columns.astype(str)
        df = self._apply_aliases(df)  # normalize headers just in case
        payload = self._payload_from_df(df)
        payload["capped"] = len(rows) == self.MAX_ROWS
        payload["upload_storage"] = {"handler": "N/A", "location": "N/A", "size": None, "temp_path": None}
        return payload

    # ---------- Internal ----------
    def _inspect_upload_storage(self, uploaded_file) -> Dict[str, Any]:
        handler = type(uploaded_file).__name__ if uploaded_file is not None else "Unknown"
        if isinstance(uploaded_file, InMemoryUploadedFile):
            return {"handler": handler, "location": "ram", "size": getattr(uploaded_file, "size", None), "temp_path": None}
        if isinstance(uploaded_file, TemporaryUploadedFile):
            return {"handler": handler, "location": "disk", "size": getattr(uploaded_file, "size", None), "temp_path": uploaded_file.temporary_file_path()}
        return {"handler": handler, "location": "unknown", "size": getattr(uploaded_file, "size", None), "temp_path": None}

    def _read_df_first_n(self, uploaded_file, n: int) -> pd.DataFrame:
        """
        Reads first N data rows using header at row 1 for XLSX and CSV.
        """
        name = (getattr(uploaded_file, "name", "") or "").lower()
        if not (name.endswith(".csv") or name.endswith(".xlsx")):
            raise ValueError("Unsupported file type. Only .csv or .xlsx are allowed.")

        buf = uploaded_file.file if hasattr(uploaded_file, "file") else uploaded_file
        use_arrow = {"dtype_backend": "pyarrow"} if getattr(pd, "__version__", "0") >= "2.0.0" else {}

        if name.endswith(".csv"):
            # CSV: assume first row is header
            chunks = pd.read_csv(
                buf, dtype="string", keep_default_na=True, na_filter=True,
                encoding_errors="ignore", chunksize=10_000, **use_arrow,
            )
            dfs = []
            rows_needed = n
            for ch in chunks:
                if rows_needed <= 0:
                    break
                take = ch.iloc[:rows_needed]
                dfs.append(take)
                rows_needed -= len(take)
                if rows_needed <= 0:
                    break
            df = pd.concat(dfs, ignore_index=True) if dfs else pd.DataFrame()

        else:
            uploaded_file.seek(0)
            try:
                df = pd.read_excel(
                    uploaded_file,
                    dtype="string",
                    engine="openpyxl",
                    header=0,  # headers start on the first row
                    nrows=n,
                )
            except TypeError:
                df = pd.read_excel(
                    uploaded_file,
                    dtype="string",
                    engine="openpyxl",
                    header=0,
                )
                if len(df) > n:
                    df = df.iloc[:n].copy()

        # Normalize columns and drop fully-empty rows
        df.columns = df.columns.astype(str)
        df = df.dropna(how="all")
        return df

    def _apply_aliases(self, df: pd.DataFrame) -> pd.DataFrame:
        """
        Normalize only known aliases → canonical names, keep all other columns as-is.
        (This preserves your original headers except the normalized ones.)
        """
        if df.empty:
            return df
        mapping = {}
        for c in df.columns.astype(str):
            key = c.strip().lower()
            mapping[c] = self.ALIASES.get(key, c)  # keep original if no alias
        return df.rename(columns=mapping)

    def _build_missing_mask(self, df: pd.DataFrame) -> pd.DataFrame:
        """
        Mark a value as missing if it is NA/NaN or (for string columns) empty/whitespace.
        Only for REQUIRED_FIELDS.
        """
        missing_mask = df.isna()

        # treat empty strings as missing for string-typed cols
        str_cols = df.select_dtypes(include=["string"]).columns
        if len(str_cols):
            trimmed_empty = df[str_cols].apply(lambda s: s.str.strip().eq(""))
            missing_mask.loc[:, str_cols] = missing_mask[str_cols] | trimmed_empty

        cols = df.columns.astype(str).tolist()
        out = pd.DataFrame(False, index=df.index, columns=cols)

        # Only check the required columns you specified
        req_cols = [c for c in cols if c in self.REQUIRED_FIELDS]
        if req_cols:
            out.loc[:, req_cols] = missing_mask[req_cols]
        return out

    def _normalize_key_cols(self, df: pd.DataFrame) -> tuple[pd.Series, pd.Series]:
        """
        Use (target_name, email) as deduplication keys.
        """
        def _norm(series_name: str) -> pd.Series:
            s = df.get(series_name)
            if s is None:
                return pd.Series([None] * len(df), index=df.index, dtype="object")
            s = s.astype("string").str.strip().str.lower()
            s = s.mask(s.eq(""), None)
            return s
        return _norm("website"), _norm("email")

    def _find_system_duplicates(self, names: pd.Series, emails: pd.Series) -> set[tuple[str, str]]:
        """
        Case/whitespace-insensitive match vs DB, using (target_name, email).
        """
        from django.db.models.functions import Lower, Trim
        from users.models.company import Company

        name_set = {n for n in names.dropna().unique().tolist() if n}
        email_set = {e for e in emails.dropna().unique().tolist() if e}
        if not name_set or not email_set:
            return set()

        qs = (
            Company.objects
            .annotate(n_norm=Lower(Trim("website")), e_norm=Lower(Trim("email")))
            .filter(n_norm__in=name_set, e_norm__in=email_set)
            .values_list("n_norm", "e_norm")
        )
        return set(qs)

    def _payload_from_df(self, df: pd.DataFrame) -> Dict[str, Any]:
        df = df.dropna(how="all").copy()
        if not df.empty:
            str_cols = df.select_dtypes(include=["string"]).columns
            if len(str_cols):
                # For each row: are *all* string columns empty/whitespace?
                all_empty = df[str_cols].apply(lambda s: s.str.strip().eq(""))
                df = df[~all_empty.all(axis=1)].copy()
        total_rows = int(len(df))
        cols = set(df.columns.astype(str))

        # Required columns check
        missing_required_cols = self.REQUIRED_FIELDS - cols
        if missing_required_cols:
            return {
                "message": "Invalid file format",
                "details": f"Missing required fields: {', '.join(sorted(missing_required_cols))}",
                "rows": [],
                "missing_data_rows": [],
                "issues": {},
                "issues_exist": True,
                "processed_rows": 0,
                "columns_seen": list(df.columns.astype(str)),
                "cap_note": f"Processed up to {self.MAX_ROWS} rows for performance.",
                "duplicates_in_file_count": 0,
                "duplicates_in_file": [],
                "existing_in_system_count": 0,
                "existing_in_system": [],
            }

        if total_rows == 0:
            return {
                "message": "No records found",
                "rows": [],
                "missing_data_rows": [],
                "issues": {},
                "issues_exist": False,
                "processed_rows": 0,
                "columns_seen": list(df.columns.astype(str)),
                "cap_note": f"Processed up to {self.MAX_ROWS} rows for performance.",
                "duplicates_in_file_count": 0,
                "duplicates_in_file": [],
                "existing_in_system_count": 0,
                "existing_in_system": [],
            }

        # === Missing-data detection for REQUIRED fields ===
        required_missing_mask = self._build_missing_mask(df)
        row_has_missing_required = required_missing_mask.any(axis=1)

        # === Duplicate detection (in-file + vs system) on (website, email) ===
        name_norm, email_norm = self._normalize_key_cols(df)

        # in-file duplicates (any group size >= 2), ignoring None keys
        if name_norm.isna().all() or email_norm.isna().all():
            dup_in_file_idx = []
        else:
            key_df = pd.DataFrame({"n": name_norm, "e": email_norm})
            dup_mask = key_df.duplicated(subset=["n", "e"], keep=False) & key_df["n"].notna() & key_df["e"].notna()
            dup_in_file_idx = df.index[dup_mask].tolist()

        # duplicates vs system (DB)
        sys_pairs = self._find_system_duplicates(name_norm, email_norm)
        if sys_pairs:
            existing_idx = [
                int(i) for i in df.index
                if ((name_norm.at[i] is not None) and (email_norm.at[i] is not None)
                    and (name_norm.at[i], email_norm.at[i]) in sys_pairs)
            ]
        else:
            existing_idx = []

        # Build sets for fast filtering
        dup_set = set(dup_in_file_idx)
        exist_set = set(existing_idx)
        missing_set = set(df.index[row_has_missing_required].tolist())

        # Now build the four groups (convert NaN -> None)
        def _records(indices) -> List[Dict[str, Any]]:
            if not indices:
                return []
            sub = df.loc[indices].where(pd.notna(df.loc[indices]), None).copy()
            # add computed flag so ingest can set is_validated without recomputing
            if len(indices):
                req_cols = [c for c in self.REQUIRED_FIELDS if c in sub.columns]
                sub["__is_validated"] = ~sub[req_cols].isna().any(axis=1)
                for c in req_cols:
                    # For string dtypes, also treat empty-after-trim as missing
                    if getattr(sub[c].dtype, "name", "") == "string":
                        sub["__is_validated"] &= sub[c].str.strip().ne("")
            # row_index for traceability (1-based data row if you want; keep DataFrame index here)
            out = sub.to_dict(orient="records")
            for rec, idx in zip(out, list(indices)):
                rec["row_index"] = int(idx)  # DF index as row marker; adjust if you prefer 1-based
            return out

        # 1) Missing data rows (as-is)
        missing_data_rows = _records(sorted(missing_set))

        # 2) Duplicates in file (exclude rows that are also "existing_in_system" — we’ll put those into existing)
        dup_only_indices = sorted(dup_set - exist_set)
        duplicates_in_file = _records(dup_only_indices)

        # 3) Existing in system
        existing_in_system = _records(sorted(exist_set))

        # 4) Clean "rows": valid, not missing, not duplicate, not existing
        valid_indices = [
            i for i in df.index
            if (i not in missing_set) and (i not in dup_set) and (i not in exist_set)
        ]
        rows_clean = _records(valid_indices)

        # Column missing issues summary (only required fields)
        col_missing_counts = required_missing_mask.sum(axis=0).astype(int).to_dict()
        issues = {c: f"{cnt} companies missing {c}" for c, cnt in col_missing_counts.items() if cnt > 0}
        issues_exist = bool(issues)

        return {
            "rows": rows_clean,                     # clean, valid, not dup, not existing
            "missing_data_rows": missing_data_rows, # rows with any required field missing
            "issues": issues,
            "issues_exist": issues_exist,
            "processed_rows": total_rows,
            "columns_seen": list(df.columns.astype(str)),
            "cap_note": f"Processed up to {self.MAX_ROWS} rows for performance.",
            "duplicates_in_file_count": len(duplicates_in_file),
            "duplicates_in_file": duplicates_in_file,
            "existing_in_system_count": len(existing_in_system),
            "existing_in_system": existing_in_system,
        }
