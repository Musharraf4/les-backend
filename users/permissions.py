# app_name/permissions.py
from rest_framework.permissions import BasePermission

class IsAnalyst(BasePermission):
    message = "Analyst permission required."

    def has_permission(self, request, view):
        user = request.user
        return bool(
            user and user.is_authenticated and getattr(user, "is_analyst", False)
        )

    def has_object_permission(self, request, view, obj):
        # same rule at object-level
        return self.has_permission(request, view)


class IsAnalystOrSuperuser(BasePermission):
    message = "Analyst or superuser permission required."

    def has_permission(self, request, view):
        user = request.user
        return bool(
            user and user.is_authenticated and (
                getattr(user, "is_analyst", False) or user.is_superuser
            )
        )

    def has_object_permission(self, request, view, obj):
        return self.has_permission(request, view)


class IsSuperuser(BasePermission):
    message = "Superuser permission required."

    def has_permission(self, request, view):
        user = request.user
        return bool(user and user.is_authenticated and user.is_superuser)

    def has_object_permission(self, request, view, obj):
        return self.has_permission(request, view)
