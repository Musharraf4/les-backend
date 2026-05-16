# users/constants/company_headers.py
import re

# ---------------------------------------------------------------------
# Exact headers from the sheet (in order)
# ---------------------------------------------------------------------
ORIGINAL_HEADERS = [
    "Sr.",
    "Target Name",
    "Lead Date",
    "Bucket",
    "Finder",
    "Website",
    "Contact  Designation",
    "Sector",
    "Name",
    "Phone Number",
    "Email",
    "Industry",
    "Region/Country",
    "Business Overview",
    "Latest Available Revenue ($)",
    "Revenue Growth (%)",
    "EBITDA ($)",
    "EBITDA Margin (%)",
    "Latest PMV ($M)",
    "SPAC Readiness",
    "PartnerCap Readiness",
    "Intro-act Readiness",
    "Sources/References",
    "Comment",
]

# ---------------------------------------------------------------------
# Map exact header → safe Django field name (strict, exact match)
# ---------------------------------------------------------------------
FIELD_MAP = {
    "Sr.": "sr",
    "Target Name": "target_name",
    "Lead Date": "lead_date",
    "Bucket": "bucket",
    "Finder": "finder",
    "Website": "website",
    "Contact  Designation": "contact_designation",  # note: double space in source
    "Sector": "sector",
    "Name": "contact_person",
    "Phone Number": "phone",
    "Email": "email",
    "Industry": "industry",
    "Region/Country": "hq_location",
    "Business Overview": "business_overview",
    "Latest Available Revenue ($)": "latest_available_revenue_usd",
    "Revenue Growth (%)": "revenue_growth_pct",
    "EBITDA ($)": "ebitda_usd",
    "EBITDA Margin (%)": "ebitda_margin_pct",
    "Latest PMV ($M)": "latest_pmv_musd",
    "SPAC Readiness": "spac_readiness",
    "PartnerCap Readiness": "partnercap_readiness",
    "Intro-act Readiness": "introact_readiness",
    "Sources/References": "sources_references",
    "Comment": "comment",
}

# Reverse map for convenience (model field -> original sheet header)
FIELD_MAP_REV = {v: k for k, v in FIELD_MAP.items()}

# ---------------------------------------------------------------------
# Normalization & tolerant alias mapping
# ---------------------------------------------------------------------
def normalize_header_key(k: str) -> str:
    """
    Normalize header text for robust matching:
      - strip leading/trailing whitespace
      - collapse internal whitespace to single spaces
      - lowercase
    """
    if not isinstance(k, str):
        k = "" if k is None else str(k)
    k = k.strip()
    k = re.sub(r"\s+", " ", k)
    return k.lower()

# Canonical alias map: normalized header -> model field name
# (Covers spacing variants, synonyms, minor typos)
CANONICAL_ALIASES = {
    # Required / core fields
    "target name": "target_name",
    "company name": "target_name",
    "target": "target_name",
    "target company": "target_name",

    "email": "email",
    "email address": "email",
    "e-mail": "email",
    "e mail": "email",

    "website": "website",
    "web site": "website",
    "site": "website",
    "url": "website",

    "industry": "industry",
    "sector": "industry",
    "industry sector": "industry",

    # Other known columns in your sheet
    "sr.": "sr",
    "lead date": "lead_date",
    "bucket": "bucket",
    "finder": "finder",

    # collapse double-space variant to single space during normalize_header_key()
    "contact designation": "contact_designation",
    "designation": "contact_designation",

    "sector (non-canonical)": "sector",  # if you ever keep both industry & sector
    "name": "contact_person",
    "contact person": "contact_person",

    "phone number": "phone",
    "phone": "phone",
    "telephone": "phone",
    "tel": "phone",

    "region/country": "hq_location",
    "region / country": "hq_location",
    "country": "hq_location",
    "region": "hq_location",

    "business overview": "business_overview",

    "latest available revenue ($)": "latest_available_revenue_usd",
    "revenue (usd)": "latest_available_revenue_usd",
    "revenue (usd m)": "latest_available_revenue_usd",
    "revenue": "latest_available_revenue_usd",

    "revenue growth (%)": "revenue_growth_pct",
    "revenue growth": "revenue_growth_pct",

    "ebitda ($)": "ebitda_usd",
    "ebitda": "ebitda_usd",

    "ebitda margin (%)": "ebitda_margin_pct",
    "ebitda margin": "ebitda_margin_pct",

    "latest pmv ($m)": "latest_pmv_musd",
    "pmv ($m)": "latest_pmv_musd",
    "pmv": "latest_pmv_musd",

    "spac readiness": "spac_readiness",
    "partnercap readiness": "partnercap_readiness",
    "intro-act readiness": "introact_readiness",
    "intro act readiness": "introact_readiness",

    "sources/references": "sources_references",
    "sources / references": "sources_references",
    "sources": "sources_references",
    "references": "sources_references",

    "comment": "comment",
}

# Model fields set derived from FIELD_MAP (for direct acceptance of canonical keys)
MODEL_FIELDS = set(FIELD_MAP.values())

def resolve_to_field(header: str):
    """
    Resolve an incoming header to a model field name using:
      1) exact FIELD_MAP match
      2) normalized CANONICAL_ALIASES match
      3) if header itself is already a model field, accept it
    Returns the model field name or None if no mapping is found.
    """
    if header in FIELD_MAP:
        return FIELD_MAP[header]

    norm = normalize_header_key(header)
    if norm in CANONICAL_ALIASES:
        return CANONICAL_ALIASES[norm]

    # already-canonical key (e.g., 'target_name')
    if header in MODEL_FIELDS:
        return header

    return None
