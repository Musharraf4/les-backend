# users/management/commands/generate_companies_file_v3.py
import random
import string
from pathlib import Path
from typing import List
import datetime as dt

import numpy as np
import pandas as pd
from django.core.management.base import BaseCommand, CommandParser

# ===== EXACT HEADERS FROM YOUR TEMPLATE (do not change spacing) =====
NEW_FILE_HEADERS = [
    "Sr.",
    "Target Name",
    "Lead Date",
    "Bucket",
    "Finder",
    "Website",
    "Contact  Designation ",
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

DEFAULT_REQUIRED = {"Website", "Email", "Target Name", "Industry"}


class Command(BaseCommand):
    help = "Generate companies CSV/XLSX matching the new template, with English names/regions/phones."

    def add_arguments(self, parser: CommandParser) -> None:
        parser.add_argument("--rows", type=int, default=500, help="Rows to generate (default: 500)")
        parser.add_argument("--format", choices=["csv", "xlsx"], default="csv", help="csv or xlsx")
        parser.add_argument("--out", type=str, default="companies_new_english", help="Output path without extension")
        parser.add_argument("--seed", type=int, default=42, help="Random seed (default: 42)")
        parser.add_argument("--missing-prob", type=float, default=0.0,
                            help="Probability (0-1) that a nullable cell is blank")
        parser.add_argument("--nullable-columns", type=str,
                            default="Comment,Sources/References,Business Overview",
                            help="Comma-separated list of columns allowed to be blank")
        parser.add_argument("--required-columns", type=str,
                            default="Website,Email,Target Name,Industry",
                            help="Comma-separated list of required columns")

    # ---------------- English name/city/region pools ----------------
    EN_FIRST = [
        "James","Mary","John","Patricia","Robert","Jennifer","Michael","Linda","William","Elizabeth",
        "David","Barbara","Richard","Susan","Joseph","Jessica","Thomas","Sarah","Charles","Karen",
        "Christopher","Nancy","Daniel","Lisa","Matthew","Margaret","Anthony","Betty","Mark","Sandra",
        "Paul","Ashley","Andrew","Kimberly","Joshua","Emily","Kenneth","Donna","Kevin","Michelle"
    ]
    EN_LAST = [
        "Smith","Johnson","Williams","Brown","Jones","Garcia","Miller","Davis","Rodriguez","Martinez",
        "Hernandez","Lopez","Gonzalez","Wilson","Anderson","Thomas","Taylor","Moore","Jackson","Martin",
        "Lee","Perez","Thompson","White","Harris","Sanchez","Clark","Ramirez","Lewis","Robinson"
    ]
    FINDERS = [
        "John Carter","Emma Wilson","Oliver Brown","Sophia Thompson","Liam Harris","Ava Robinson",
        "Mason Walker","Mia Lewis","Ethan Hall","Isabella Young"
    ]

    DESIGNATIONS = ["CEO","COO","CTO","Director","VP Sales","Head of Marketing","Operations Manager","Analyst","Partner"]
    BUCKETS = ["A","B","C","D"]
    SECTORS = ["Technology","Finance","Healthcare","Retail","Energy","Logistics","Education","Media","Manufacturing"]
    INDUSTRIES = ["Software","Fintech","MedTech","E-commerce","Telecom","Industrial","Consumer","SaaS","Cybersecurity"]
    READINESS = ["Yes","No","Maybe"]

    # English-speaking countries/regions + cities for flavor
    REGIONS_EN = {
        "USA": {
            "regions": ["Northeast","Midwest","South","West"],
            "cities": ["New York","Los Angeles","Chicago","Houston","Phoenix","Philadelphia","San Diego","Dallas","San Jose","Austin"]
        },
        "UK": {
            "regions": ["England","Scotland","Wales","Northern Ireland"],
            "cities": ["London","Manchester","Birmingham","Glasgow","Edinburgh","Cardiff","Belfast","Leeds","Liverpool","Bristol"]
        },
        "Canada": {
            "regions": ["Ontario","Quebec","British Columbia","Alberta","Manitoba","Nova Scotia"],
            "cities": ["Toronto","Montreal","Vancouver","Calgary","Ottawa","Edmonton","Quebec City","Winnipeg","Halifax","Victoria"]
        },
        "Australia": {
            "regions": ["New South Wales","Victoria","Queensland","Western Australia","South Australia"],
            "cities": ["Sydney","Melbourne","Brisbane","Perth","Adelaide","Canberra","Gold Coast"]
        },
        "Ireland": {
            "regions": ["Leinster","Munster","Connacht","Ulster"],
            "cities": ["Dublin","Cork","Limerick","Galway","Waterford"]
        },
        "New Zealand": {
            "regions": ["North Island","South Island"],
            "cities": ["Auckland","Wellington","Christchurch","Hamilton","Tauranga","Dunedin"]
        }
    }

    # ---------------- Phone formats (English-speaking) ----------------
    @staticmethod
    def _phone_usa():
        # +1 NXX NXX XXXX
        a = random.randint(200, 989)
        b = random.randint(200, 989)
        c = random.randint(0000, 9999)
        return f"+1 {a} {b} {c:04d}"

    @staticmethod
    def _phone_uk():
        # +44 7xxx xxxxxx (mobile-ish)
        a = random.randint(7000, 7999)
        b = random.randint(0, 999999)
        return f"+44 {a} {b:06d}"

    @staticmethod
    def _phone_canada():
        # +1 NXX NXX XXXX (same scheme as US)
        a = random.randint(200, 989)
        b = random.randint(200, 989)
        c = random.randint(0, 9999)
        return f"+1 {a} {b} {c:04d}"

    @staticmethod
    def _phone_aus():
        # +61 4xx xxx xxx (mobile-ish)
        a = random.randint(400, 499)
        b = random.randint(0, 999)
        c = random.randint(0, 999)
        return f"+61 {a} {b:03d} {c:03d}"

    @staticmethod
    def _phone_ire():
        # +353 8x xxx xxxx
        a = random.randint(80, 89)
        b = random.randint(0, 999)
        c = random.randint(0, 9999)
        return f"+353 {a} {b:03d} {c:04d}"

    @staticmethod
    def _phone_nz():
        # +64 2x xxx xxxx
        a = random.randint(20, 29)
        b = random.randint(0, 999)
        c = random.randint(0, 9999)
        return f"+64 {a} {b:03d} {c:04d}"

    def _random_phone_for_country(self, country: str) -> str:
        return {
            "USA": self._phone_usa,
            "UK": self._phone_uk,
            "Canada": self._phone_canada,
            "Australia": self._phone_aus,
            "Ireland": self._phone_ire,
            "New Zealand": self._phone_nz,
        }.get(country, self._phone_usa)()

    # ---------------- Helpers ----------------
    @staticmethod
    def _company_name() -> str:
        prefixes = ["Blue","Silver","Green","Nova","Quantum","Vertex","Peak","Orbit","Alpha","Prime","Urban","Sky","Aero","Apex","Core"]
        suffixes = ["Labs","Systems","Solutions","Technologies","Ventures","Industries","Holdings","Global","Networks","Dynamics","Works","Logistics"]
        return f"{random.choice(prefixes)} {random.choice(suffixes)}"

    @staticmethod
    def _slugify(name: str) -> str:
        s = "".join(ch.lower() if ch.isalnum() else "-" for ch in name)
        while "--" in s:
            s = s.replace("--", "-")
        return s.strip("-")

    @staticmethod
    def _email_for(slug: str) -> str:
        user = "".join(random.choices(string.ascii_lowercase, k=random.randint(5, 9)))
        return f"{user}@{slug}.com"

    @staticmethod
    def _lead_date() -> str:
        start = dt.date(2023, 1, 1).toordinal()
        end = dt.date(2025, 10, 1).toordinal()
        return dt.date.fromordinal(random.randint(start, end)).strftime("%Y-%m-%d")

    def handle(self, *args, **opts):
        rows: int = max(1, int(opts["rows"]))
        out_base: str = opts["out"]
        fmt: str = opts["format"]
        seed: int = int(opts["seed"])
        p_missing: float = max(0.0, min(1.0, float(opts["missing_prob"])))

        # Parse nullable/required lists and clamp to known headers
        nullable_columns: List[str] = [c.strip() for c in (opts.get("nullable_columns") or "").split(",") if c.strip()]
        required_columns: List[str] = [c.strip() for c in (opts.get("required_columns") or "").split(",") if c.strip()]
        nullable_columns = [c for c in nullable_columns if c in NEW_FILE_HEADERS]
        required_columns = [c for c in required_columns if c in NEW_FILE_HEADERS]
        if not required_columns:
            required_columns = [c for c in NEW_FILE_HEADERS if c in DEFAULT_REQUIRED]

        random.seed(seed)
        np.random.seed(seed)

        countries = list(self.REGIONS_EN.keys())

        data = []
        for i in range(1, rows + 1):
            cname = self._company_name()
            slug = self._slugify(cname)

            # Choose an English-speaking country and derive region/city
            country = random.choice(countries)
            region = random.choice(self.REGIONS_EN[country]["regions"])
            city = random.choice(self.REGIONS_EN[country]["cities"])

            business_overview = " ".join(random.choice(
                ["High growth", "Bootstrapped", "VC-backed", "Enterprise-focused", "SMB-focused", "Global footprint"]
            ) for _ in range(3))

            row = {
                "Sr.": i,
                "Target Name": cname,
                "Lead Date": self._lead_date(),
                "Bucket": random.choice(self.BUCKETS),
                "Finder": random.choice(self.FINDERS),
                "Website": f"https://www.{slug}.com",
                "Contact  Designation ": random.choice(self.DESIGNATIONS),  # keep exact spacing
                "Sector": random.choice(self.SECTORS),
                "Name": f"{random.choice(self.EN_FIRST)} {random.choice(self.EN_LAST)}",
                "Phone Number": self._random_phone_for_country(country),
                "Email": self._email_for(slug),
                "Industry": random.choice(self.INDUSTRIES),
                "Region/Country": f"{region}/{country}",
                "Business Overview": business_overview,
                "Latest Available Revenue ($)": round(max(0, np.random.normal(25_000_000, 10_000_000)), 2),
                "Revenue Growth (%)": round(np.random.normal(15, 10), 2),
                "EBITDA ($)": round(max(0, np.random.normal(4_000_000, 2_000_000)), 2),
                "EBITDA Margin (%)": round(np.random.normal(18, 6), 2),
                "Latest PMV ($M)": round(max(1, np.random.normal(120, 45)), 2),
                "SPAC Readiness": random.choice(self.READINESS),
                "PartnerCap Readiness": random.choice(self.READINESS),
                "Intro-act Readiness": random.choice(self.READINESS),
                "Sources/References": f"https://news.example.com/{slug}",
                "Comment": random.choice(["Follow up", "VIP", "On hold", "—", "Good fit", "Need deck"]),
            }

            # Apply missing probability only to nullable columns
            if p_missing > 0 and nullable_columns:
                for k in nullable_columns:
                    if k in row and random.random() < p_missing:
                        row[k] = ""

            # Enforce required fields never blank; regenerate sensibly
            for k in required_columns:
                if k not in row or row[k] in ("", None, float("nan")):
                    if k == "Target Name":
                        row[k] = self._company_name()
                        slug = self._slugify(row[k])
                        row["Website"] = f"https://www.{slug}.com"
                        row["Email"] = self._email_for(slug)
                    elif k == "Website":
                        row[k] = f"https://www.{self._slugify(row['Target Name'])}.com"
                    elif k == "Email":
                        row[k] = self._email_for(self._slugify(row["Target Name"]))
                    elif k == "Industry":
                        row[k] = random.choice(self.INDUSTRIES)

            data.append(row)

        df = pd.DataFrame(data, columns=NEW_FILE_HEADERS).fillna("")

        out_path = Path(f"{out_base}.{fmt}")
        if fmt == "csv":
            df.to_csv(out_path, index=False)
        else:
            try:
                with pd.ExcelWriter(out_path, engine="openpyxl") as writer:
                    df.to_excel(writer, index=False)
            except Exception as e:
                self.stderr.write(self.style.ERROR(f"Failed to write XLSX ({e}), falling back to CSV."))
                out_path = Path(f"{out_base}.csv")
                df.to_csv(out_path, index=False)

        self.stdout.write(self.style.SUCCESS(f"Generated file: {out_path.resolve()} with {rows} rows"))
