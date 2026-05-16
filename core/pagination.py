# core/pagination.py
from collections import OrderedDict
from urllib.parse import urlencode, urlsplit, urlunsplit, parse_qsl
from django.db import connection  # ⬅️ NEW (for approx_count)
from rest_framework.pagination import PageNumberPagination, CursorPagination
from rest_framework.response import Response


def _replace_qs(url: str, **params) -> str:
    """Helper: replace/add specific query params in a URL."""
    scheme, netloc, path, query, fragment = urlsplit(url)
    q = dict(parse_qsl(query, keep_blank_values=True))
    for k, v in params.items():
        if v is None:
            q.pop(k, None)
        else:
            q[k] = v
    return urlunsplit((scheme, netloc, path, urlencode(q, doseq=True), fragment))


def humanize_int(n: int) -> str:
    """
    Convert large integers into readable form:
      987      -> "987"
      1_234    -> "1.2k"
      12_345   -> "12.3k"
      10175    -> "10.1k"
      999_500  -> "1M"
      1_250_000 -> "1.3M"
    """
    abs_n = abs(n)
    if abs_n >= 1_000_000_000:
        value, suffix = n / 1_000_000_000.0, "B"
    elif abs_n >= 1_000_000:
        value, suffix = n / 1_000_000.0, "M"
    elif abs_n >= 1_000:
        value, suffix = n / 1_000.0, "k"
    else:
        return f"{n:,}"

    # round to one decimal only if it’s <1000 of that unit, else round to whole
    rounded = round(value, 1) if value < 100 else round(value)
    s = f"{rounded:.1f}".rstrip("0").rstrip(".")
    return f"{s}{suffix}"

class StandardResultsSetPagination(PageNumberPagination):
    """
    Human-friendly pagination:
      GET ?page=2&page_size=50
    """
    page_size = 25
    page_query_param = "page"
    page_size_query_param = "page_size"
    max_page_size = 200

    def get_paginated_response(self, data):
        request = self.request
        total_pages = self.page.paginator.num_pages
        count = self.page.paginator.count

        return Response(OrderedDict([
            ("meta", OrderedDict([
                ("count", count),
                ("suffix_count", humanize_int(count)),
                ("page", self.page.number),
                ("page_size", self.get_page_size(request)),
                ("total_pages", total_pages),
                ("next", self.get_next_link()),
                ("previous", self.get_previous_link()),
            ])),
            ("results", data),
        ]))


class LargeListCursorPagination(CursorPagination):
    """
    Scalable pagination for large/fast-moving lists:
      GET ?cursor=<opaque>&page_size=50[&count=1|&approx_count=1]
    Stable ordering required — we use created_at DESC, id DESC.
    """
    page_size = 200
    page_size_query_param = "page_size"
    max_page_size = 1000
    ordering = "-created_at"  # fallback to -id implicitly when equal created_at

    # ---- helpers to add counts (opt-in) ----
    def _param_true(self, name: str) -> bool:
        v = self.request.query_params.get(name)
        return v is not None and v.lower() in {"1", "true", "yes"}

    def _exact_count(self) -> int:
        # Drop ORDER BY for faster COUNT(*)
        return self._base_queryset.order_by().count()

    def _approx_count(self) -> int:
        """
        Postgres-only: quick estimate from planner for the *filtered* queryset.
        If anything fails, return 0 (caller treats as optional).
        """
        try:
            q = self._base_queryset.order_by()  # remove ordering for plan
            sql, params = q.query.sql_with_params()
            with connection.cursor() as cur:
                cur.execute("EXPLAIN (FORMAT JSON) " + sql, params)
                plan_json = cur.fetchone()[0][0]  # first row, first col, first element
            return int(plan_json["Plan"]["Plan Rows"])
        except Exception:
            return 0

    # ---- keep handles for request & base queryset so we can count later ----
    def paginate_queryset(self, queryset, request, view=None):
        self.request = request
        self._base_queryset = queryset  # filtered queryset before slicing
        return super().paginate_queryset(queryset, request, view)

    def get_paginated_response(self, data):
        next_link = self.get_next_link()
        prev_link = self.get_previous_link()

        # Extract raw cursor tokens (handy for clients)
        def _cursor_from_link(link: str):
            if not link:
                return None
            _, _, _, query, _ = urlsplit(link)
            q = dict(parse_qsl(query, keep_blank_values=True))
            return q.get("cursor")

        count = self._exact_count()  # you already had this

        meta = OrderedDict([
            ("next", next_link),
            ("previous", prev_link),
            ("next_cursor", _cursor_from_link(next_link)),
            ("previous_cursor", _cursor_from_link(prev_link)),
            ("page_size", self.get_page_size(self.request)),
            ("ordering", self.ordering),
            ("count", count),
            ("suffix_count", humanize_int(count)),  # 👈 new
        ])

        return Response(OrderedDict([
            ("meta", meta),
            ("results", data),
        ]))
