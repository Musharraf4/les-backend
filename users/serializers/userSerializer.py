from django.contrib.auth import get_user_model
from django.utils.encoding import force_str
from django.utils.http import urlsafe_base64_decode
from django.contrib.auth.tokens import PasswordResetTokenGenerator
from rest_framework import serializers
from users.models.user import CustomUser

User = get_user_model()
token_generator = PasswordResetTokenGenerator()

# users/auth_serializers.py
from rest_framework_simplejwt.serializers import TokenObtainPairSerializer

class CustomTokenObtainPairSerializer(TokenObtainPairSerializer):
    @classmethod
    def get_token(cls, user):
        token = super().get_token(user)
        # add custom claims (will be present in access/refresh)
        token["email"] = user.email
        token["is_analyst"] = bool(getattr(user, "is_analyst", False))
        token["is_superadmin"] = bool(getattr(user, "is_superuser", False))  # from PermissionsMixin
        return token

    def validate(self, attrs):
        data = super().validate(attrs)
        # include user object in the login response body
        u = self.user
        data["user"] = {
            "id": u.id,
            "email": u.email,
            "is_analyst": bool(getattr(u, "is_analyst", False)),
            "is_superadmin": bool(getattr(u, "is_superuser", False)),
        }
        return data


class CustomUserSerializer(serializers.ModelSerializer):
    class Meta:
        model = CustomUser
        fields = ['id', 'email', 'first_name', 'last_name']  # add your fields
        read_only_fields = ['id']  # id should not be updated


class AnalystListUserSerializer(serializers.ModelSerializer):
    class Meta:
        model = User
        fields = ["id", "email", "first_name", "last_name", "is_active", "is_analyst", "date_joined"]

class InviteCreateSerializer(serializers.Serializer):
    email = serializers.EmailField()

    def validate_email(self, value):
        return value


class AcceptInviteSerializer(serializers.Serializer):
    uid = serializers.CharField()
    token = serializers.CharField()
    password = serializers.CharField(min_length=8, write_only=True)

    def validate(self, attrs):
        try:
            uid = force_str(urlsafe_base64_decode(attrs["uid"]))
            user = User.objects.get(pk=uid)
        except Exception:
            raise serializers.ValidationError({"uid": "Invalid link."})

        if not token_generator.check_token(user, attrs["token"]):
            raise serializers.ValidationError({"token": "Link is invalid or expired."})

        attrs["user"] = user
        return attrs

    def save(self, **kwargs):
        user = self.validated_data["user"]
        password = self.validated_data["password"]
        user.set_password(password)
        user.is_active = True
        user.is_analyst = True  # ensure analyst role
        user.save(update_fields=["password", "is_active", "is_analyst"])
        return user
