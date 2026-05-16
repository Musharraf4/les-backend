# users/apis/global_history.py
from datetime import datetime

from django.utils import timezone
from django.db.models import Q

from rest_framework import viewsets, permissions
from rest_framework.response import Response

from core.pagination import LargeListCursorPagination  # or your default
from users.models.audit import GlobalHistoryEntry
from users.serializers.audit import GlobalHistoryEntrySerializer


class GlobalHistoryEntryViewSet(viewsets.ReadOnlyModelViewSet):
    """
    Global history feed.

    GET /api/global-history/
    Optional filters (query params):

      - ?history_user=<user_id>
      - ?object_user=<user_id>
      - ?user=<user_id>            # matches history_user OR object_user

      - ?from=<ISO8601 datetime or YYYY-MM-DD>
      - ?to=<ISO8601 datetime or YYYY-MM-DD>

      - ?app_label=users
      - ?model_name=fileupload

    If no filters are provided, returns all entries (paginated, newest first).
    """

    queryset = (
        GlobalHistoryEntry.objects
        .select_related("history_user", "object_user", "content_type")
        .order_by("-history_date")
    )
    serializer_class = GlobalHistoryEntrySerializer
    permission_classes = [permissions.IsAuthenticated]
    pagination_class = LargeListCursorPagination  # or any DRF pagination class

    def _parse_dt(self, value):
        """
        Try to parse 'YYYY-MM-DD' or full ISO8601.
        Returns aware datetime in current timezone, or None if invalid.
        """
        if not value:
            return None

        value = value.strip()
        try:
            # Try full ISO first
            dt = datetime.fromisoformat(value)
        except ValueError:
            try:
                # Fallback: just a date
                dt = datetime.strptime(value, "%Y-%m-%d")
            except ValueError:
                return None

        if timezone.is_naive(dt):
            dt = timezone.make_aware(dt, timezone.get_current_timezone())
        return dt

    def get_queryset(self):
        qs = super().get_queryset()
        p = self.request.query_params

        # --- user filters ---
        user_param = p.get("user")  # matches history_user OR object_user
        history_user = p.get("history_user")
        object_user = p.get("object_user")

        if user_param:
            qs = qs.filter(
                Q(history_user_id=user_param) | Q(object_user_id=user_param)
            )
        else:
            if history_user:
                qs = qs.filter(history_user_id=history_user)
            if object_user:
                qs = qs.filter(object_user_id=object_user)

        # --- time range filters ---
        from_param = self._parse_dt(p.get("from"))
        to_param = self._parse_dt(p.get("to"))

        if from_param:
            qs = qs.filter(history_date__gte=from_param)
        if to_param:
            qs = qs.filter(history_date__lte=to_param)

        # --- app/model filters ---
        app_label = p.get("app_label")
        model_name = p.get("model_name")

        if app_label:
            qs = qs.filter(app_label=app_label)
        if model_name:
            qs = qs.filter(model_name=model_name)

        return qs
