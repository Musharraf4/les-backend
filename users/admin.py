from django.contrib import admin
from django.urls import reverse
from django.utils.html import format_html
from django.utils.safestring import mark_safe

from .models import CustomUser, Company, FileUpload, CompanyNote, CompanyAttachment, EmailTemplate, GlobalHistoryEntry
from simple_history.admin import SimpleHistoryAdmin


# Register your models here.
admin.site.register(CustomUser)
admin.site.register(Company)
admin.site.register(CompanyNote)
admin.site.register(EmailTemplate)


@admin.register(FileUpload)
class FileUploadAdmin(SimpleHistoryAdmin):
    list_display = ("user", "file", "uploaded_at", "pipeline_created")
    # These are fields on FileUpload itself – DO NOT use history_* here
    history_list_display = ["file", "pipeline_created"]


@admin.register(GlobalHistoryEntry)
class GlobalHistoryEntryAdmin(admin.ModelAdmin):
    list_display = (
        "history_date",
        "history_type_badge",
        "model_name",
        "object_link",
        "history_user",
        "short_changes",
    )
    list_filter = ("history_type", "history_user")
    search_fields = (
        "object_repr",
        "object_id",
        "history_user__email",
        "history_user__username",
        "object_user__email",
        "object_user__username",
    )
    readonly_fields = (
        "content_type",
        "object_id",
        "content_object",
        "model_name",
        "object_repr",
        "history_type",
        "history_date",
        "history_user",
        "changes",
        "created_at",
    )

    def has_add_permission(self, request):
        return False

    def has_change_permission(self, request, obj=None):
        return False

    # ----- Pretty helpers -----

    def history_type_badge(self, obj):
        label_map = {"+": "Created", "~": "Changed", "-": "Deleted"}
        color_map = {"+": "#16a34a", "~": "#2563eb", "-": "#dc2626"}
        label = label_map.get(obj.history_type, obj.history_type)
        color = color_map.get(obj.history_type, "#6b7280")
        return format_html(
            '<span style="padding:2px 6px;border-radius:999px;font-size:11px;'
            'background-color:{}20;color:{};border:1px solid {}40;">{}</span>',
            color,
            color,
            color,
            label,
        )

    history_type_badge.short_description = "Type"

    def object_link(self, obj):
        """
        Clickable link to the original object in admin (if it still exists).
        """
        if not obj.content_object:
            return obj.object_repr
        try:
            url = reverse(
                f"admin:{obj.app_label}_{obj.model_name}_change",
                args=[obj.object_id],
            )
            return format_html('<a href="{}">{}</a>', url, obj.object_repr)
        except Exception:
            # If reverse fails (e.g. model not registered in admin)
            return obj.object_repr

    object_link.short_description = "Object"

    def short_changes(self, obj):
        """
        Compact list of changed fields, collapsed if very big.
        """
        if not obj.changes:
            return "-"

        parts = []
        for field, diff in obj.changes.items():
            old = diff.get("old")
            new = diff.get("new")
            parts.append(f"<strong>{field}</strong>: {old} → {new}")

        html = "<br>".join(parts)

        # if long, wrap in <details> so it's collapsible
        if len(html) > 200:  # tweak threshold as you like
            wrapped = (
                "<details>"
                "<summary>Show changes "
                f"({len(obj.changes)} fields)</summary>"
                f"<div style='margin-top:4px'>{html}</div>"
                "</details>"
            )
            return mark_safe(wrapped)

        # short ones stay inline
        return mark_safe(html)

    short_changes.short_description = "Changed fields"