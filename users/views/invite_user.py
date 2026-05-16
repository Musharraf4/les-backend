# users/views.py
from django.contrib.auth import get_user_model
from django.db import transaction
from drf_yasg import openapi
from drf_yasg.utils import swagger_auto_schema
from rest_framework import permissions, status
from rest_framework.response import Response
from rest_framework.views import APIView

from ..serializers.userSerializer import InviteCreateSerializer, AcceptInviteSerializer
from ..utils.send_invite import send_invite_email

User = get_user_model()

class InviteCreateView(APIView):
    """
    POST { "email": "analyst@example.com" }
    Creates or reuses a user, sets is_analyst, is_active=False (if newly created),
    and emails an invite link.
    """
    permission_classes = [permissions.IsAdminUser]  # adjust to your needs

    @swagger_auto_schema(
        operation_summary="Invite an analyst",
        operation_description="Create (or reuse) a user and email an invite link to set password.",
        request_body=InviteCreateSerializer,
        responses={200: openapi.Response(description="Invite sent.")},
    )
    @transaction.atomic
    def post(self, request):
        serializer = InviteCreateSerializer(data=request.data)
        serializer.is_valid(raise_exception=True)
        email = serializer.validated_data["email"].lower()

        user, created = User.objects.get_or_create(
            email=email,
            defaults={
                "is_active": False,
                "is_analyst": True,
            },
        )

        # If user already exists, you can decide policy:
        # - If already active, optionally re-send a reset invite
        # - If inactive, just send invite again
        if created:
            # Optionally set names if provided: first_name/last_name
            pass
        else:
            # Ensure analyst flag if you’re using this role
            if not user.is_analyst:
                user.is_analyst = True
                user.save(update_fields=["is_analyst"])

        send_invite_email(user)
        return Response(
            {"detail": "Invite sent."},
            status=status.HTTP_200_OK
        )


class AcceptInviteView(APIView):
    """
    POST { "uid": "...", "token": "...", "password": "new-strong-pass" }
    Verifies token and sets password. Activates account and ensures is_analyst=True.
    """
    permission_classes = [permissions.AllowAny]

    @swagger_auto_schema(
        operation_summary="Set User password",
        operation_description="Set password of invited user",
        request_body=AcceptInviteSerializer,
    )
    def post(self, request):
        serializer = AcceptInviteSerializer(data=request.data)
        serializer.is_valid(raise_exception=True)
        serializer.save()
        return Response({"detail": "Password set. You can log in now."})
