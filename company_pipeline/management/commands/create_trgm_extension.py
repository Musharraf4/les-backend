# company_pipeline/management/commands/create_trgm_extension.py
from django.core.management.base import BaseCommand
from django.db import connection
from django.db.utils import ProgrammingError
from users.models.company import Company  # adjust if needed


def q(name: str) -> str:
    return connection.ops.quote_name(name)


def schema_table(db_table: str):
    if "." in db_table:
        s, t = db_table.split(".", 1)
        return s, t
    with connection.cursor() as cur:
        cur.execute("SELECT current_schema()")
        (s,) = cur.fetchone()
    return s, db_table


def table_exists(schema: str, table: str) -> bool:
    with connection.cursor() as cur:
        cur.execute("""
            SELECT 1 FROM information_schema.tables
            WHERE table_schema=%s AND table_name=%s
        """, [schema, table])
        return cur.fetchone() is not None


def index_exists(schema: str, index: str) -> bool:
    with connection.cursor() as cur:
        cur.execute("""
            SELECT 1 FROM pg_indexes
            WHERE schemaname=%s AND indexname=%s
        """, [schema, index])
        return cur.fetchone() is not None


class Command(BaseCommand):
    help = "Enable unaccent/pg_trgm, add tsvector+trigger, and create IMMUTABLE-unaccent TRGM indexes for fast search."

    def handle(self, *args, **opts):
        self.stdout.write(self.style.NOTICE("Running search index setup..."))

        # 0) Extensions
        with connection.cursor() as cur:
            cur.execute("CREATE EXTENSION IF NOT EXISTS unaccent;")
            cur.execute("CREATE EXTENSION IF NOT EXISTS pg_trgm;")

        # 1) Resolve table
        db_table = Company._meta.db_table
        schema, table = schema_table(db_table)
        if not table_exists(schema, table):
            self.stdout.write(self.style.ERROR(
                f"Table {schema}.{table} not found. Run migrations first."
            ))
            return
        full_table = f"{q(schema)}.{q(table)}"

        # 2) Ensure search_text column (plain tsvector)
        with connection.cursor() as cur:
            cur.execute(f"""
                DO $$
                BEGIN
                  IF NOT EXISTS (
                    SELECT 1 FROM information_schema.columns
                    WHERE table_schema=%s AND table_name=%s AND column_name='search_text'
                  ) THEN
                    ALTER TABLE {full_table} ADD COLUMN search_text tsvector;
                  END IF;
                END $$;
            """, [schema, table])

        # 3) Trigger to maintain search_text (no immutability requirements here)
        func_name = f"{table}_searchtext_update"
        trig_name = f"{table}_searchtext_trigger"

        with connection.cursor() as cur:
            cur.execute(f"""
                CREATE OR REPLACE FUNCTION {q(schema)}.{q(func_name)}()
                RETURNS trigger
                LANGUAGE plpgsql
                AS $$
                BEGIN
                  NEW.search_text :=
                    setweight(to_tsvector('simple', unaccent(coalesce(lower(NEW.target_name),''))), 'A') ||
                    setweight(to_tsvector('simple', unaccent(coalesce(lower(NEW.industry),''))), 'B');
                  RETURN NEW;
                END $$;
            """)
            cur.execute(f'DROP TRIGGER IF EXISTS {q(trig_name)} ON {full_table};')
            cur.execute(f"""
                CREATE TRIGGER {q(trig_name)}
                BEFORE INSERT OR UPDATE OF target_name, industry
                ON {full_table}
                FOR EACH ROW
                EXECUTE FUNCTION {q(schema)}.{q(func_name)}();
            """)

        # 4) Backfill
        self.stdout.write(self.style.NOTICE("Backfilling search_text..."))
        with connection.cursor() as cur:
            cur.execute(f"""
                UPDATE {full_table} SET search_text =
                    setweight(to_tsvector('simple', unaccent(coalesce(lower(target_name),''))), 'A') ||
                    setweight(to_tsvector('simple', unaccent(coalesce(lower(industry),''))), 'B')
                WHERE search_text IS NULL;
            """)

        # 5) Create an IMMUTABLE wrapper over unaccent(dict, text)
        #    Using the explicit dictionary name makes the function deterministic.
        with connection.cursor() as cur:
            cur.execute(f"""
                CREATE OR REPLACE FUNCTION {q(schema)}.immutable_unaccent(text)
                RETURNS text
                LANGUAGE sql
                IMMUTABLE
                PARALLEL SAFE
                AS $$
                    SELECT unaccent('public.unaccent', $1)
                $$;
            """)

        # 6) Indexes (CONCURRENTLY). Use immutable_unaccent(lower(col)) so expression is IMMUTABLE.
        ix_search = f"ix_{table}_search_text_gin"
        ix_web    = f"ix_{table}_website_trgm"
        ix_email  = f"ix_{table}_email_trgm"
        ix_tname  = f"ix_{table}_tname_trgm"
        ix_ind    = f"ix_{table}_industry_trgm"

        def create_idx(sql: str, name: str):
            if index_exists(schema, name):
                self.stdout.write(self.style.NOTICE(f"✓ {name} exists"))
                return
            try:
                with connection.cursor() as cur:
                    cur.execute(sql)
                self.stdout.write(self.style.SUCCESS(f"✓ Created {name}"))
            except ProgrammingError as e:
                self.stdout.write(self.style.WARNING(f"! Skipped {name}: {e}"))

        # GIN on tsvector
        create_idx(
            f"""CREATE INDEX CONCURRENTLY {q(ix_search)}
                ON {full_table} USING GIN (search_text);""",
            ix_search
        )

        # TRGM GIN on immutable_unaccent(lower(...))
        create_idx(
            f"""CREATE INDEX CONCURRENTLY {q(ix_web)}
                ON {full_table} USING GIN (({q(schema)}.immutable_unaccent(lower(website))) gin_trgm_ops);""",
            ix_web
        )
        create_idx(
            f"""CREATE INDEX CONCURRENTLY {q(ix_email)}
                ON {full_table} USING GIN (({q(schema)}.immutable_unaccent(lower(email))) gin_trgm_ops);""",
            ix_email
        )
        create_idx(
            f"""CREATE INDEX CONCURRENTLY {q(ix_tname)}
                ON {full_table} USING GIN (({q(schema)}.immutable_unaccent(lower(target_name))) gin_trgm_ops);""",
            ix_tname
        )
        create_idx(
            f"""CREATE INDEX CONCURRENTLY {q(ix_ind)}
                ON {full_table} USING GIN (({q(schema)}.immutable_unaccent(lower(industry))) gin_trgm_ops);""",
            ix_ind
        )

        self.stdout.write(self.style.SUCCESS("✅ Search setup complete."))
