# users/views.py
from django.contrib.auth import get_user_model
from rest_framework.generics import GenericAPIView
from rest_framework import permissions, filters, status
from rest_framework.response import Response
from drf_yasg.utils import swagger_auto_schema
from drf_yasg import openapi
from rest_framework_simplejwt.views import TokenObtainPairView

from ..serializers.userSerializer import AnalystListUserSerializer
from ..serializers.userSerializer import CustomTokenObtainPairSerializer

User = get_user_model()


class CustomTokenObtainPairView(TokenObtainPairView):
    serializer_class = CustomTokenObtainPairSerializer
    permission_classes = [permissions.AllowAny]




class AnalystUserView(GenericAPIView):
    """
    - GET: List analysts (with filters)
    - DELETE: Delete an analyst by ID
    """
    permission_classes = [permissions.IsAdminUser]
    serializer_class = AnalystListUserSerializer
    filter_backends = [filters.SearchFilter, filters.OrderingFilter]
    search_fields = ["email", "first_name", "last_name"]
    ordering_fields = ["id", "email", "first_name", "last_name", "date_joined", "is_active"]
    ordering = ["-date_joined"]

    def get_queryset(self):
        qs = User.objects.filter(is_analyst=True)
        is_active = self.request.query_params.get("is_active")
        if is_active is not None:
            if is_active.lower() in ("true", "1", "yes"):
                qs = qs.filter(is_active=True)
            elif is_active.lower() in ("false", "0", "no"):
                qs = qs.filter(is_active=False)
        return qs


    @swagger_auto_schema(
        operation_summary="List analysts",
        manual_parameters=[
            openapi.Parameter("search", openapi.IN_QUERY, description="Search email/first_name/last_name", type=openapi.TYPE_STRING),
            openapi.Parameter("ordering", openapi.IN_QUERY, description="Order by field (e.g. email or -date_joined)", type=openapi.TYPE_STRING),
            openapi.Parameter("is_active", openapi.IN_QUERY, description="Filter active analysts: true/false", type=openapi.TYPE_STRING),
        ],
        responses={200: AnalystListUserSerializer(many=True)},
    )
    def get(self, request):
        queryset = self.filter_queryset(self.get_queryset())
        page = self.paginate_queryset(queryset)
        if page is not None:
            serializer = self.get_serializer(page, many=True)
            return self.get_paginated_response(serializer.data)
        serializer = self.get_serializer(queryset, many=True)
        return Response(serializer.data)

    # -------- DELETE --------
    @swagger_auto_schema(
        operation_summary="Delete an analyst",
        manual_parameters=[
            openapi.Parameter("pk", openapi.IN_QUERY, description="Analyst user ID to delete", type=openapi.TYPE_INTEGER, required=True),
        ],
        responses={204: "Deleted", 400: "Bad request", 404: "Not found"},
    )
    def delete(self, request):
        pk = request.query_params.get("pk")
        if not pk:
            return Response({"detail": "pk query parameter is required."}, status=status.HTTP_400_BAD_REQUEST)

        try:
            user = User.objects.get(pk=pk, is_analyst=True)
        except User.DoesNotExist:
            return Response({"detail": "Analyst not found."}, status=status.HTTP_404_NOT_FOUND)

        if request.user.id == user.id:
            return Response({"detail": "You cannot delete your own account."}, status=status.HTTP_400_BAD_REQUEST)

        if user.is_superuser:
            return Response({"detail": "Cannot delete a superadmin analyst."}, status=status.HTTP_400_BAD_REQUEST)

        user.delete()
        return Response(status=status.HTTP_204_NO_CONTENT)
