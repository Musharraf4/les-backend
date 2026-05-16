# users/serializers/audit.py
from rest_framework import serializers
from users.models.audit import GlobalHistoryEntry


class GlobalHistoryEntrySerializer(serializers.ModelSerializer):
    history_user_email = serializers.EmailField(
        source="history_user.email", read_only=True
    )
    object_user_email = serializers.EmailField(
        source="object_user.email", read_only=True
    )
    action = serializers.SerializerMethodField()

    class Meta:
        model = GlobalHistoryEntry
        fields = [
            "id",
            "history_date",
            "history_type",
            "app_label",
            "model_name",
            "object_id",
            "object_repr",
            "history_user",
            "history_user_email",
            "object_user",
            "object_user_email",
            "changes",
            "action"
        ]

    def get_action(self, obj):
        return {
            "+": "Created",
            "~": "Updated",
            "-": "Deleted",
        }.get(obj.history_type, "Unknown")

