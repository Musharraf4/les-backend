# users/models.py

from django.contrib.auth.models import AbstractBaseUser, PermissionsMixin
from django.db import models
from django.utils.translation import gettext_lazy as _
from users.managers import CustomUserManager


class CustomUser(AbstractBaseUser, PermissionsMixin):
    email = models.EmailField(_("email address"), unique=True)
    first_name = models.CharField(max_length=150, blank=True)
    last_name = models.CharField(max_length=150, blank=True)
    is_staff = models.BooleanField(default=False)
    is_active = models.BooleanField(default=True)
    date_joined = models.DateTimeField(auto_now_add=True)

    is_analyst = models.BooleanField(default=True)

    # Tell Django we want to use email as the username field
    USERNAME_FIELD = "email"
    REQUIRED_FIELDS = []  # no extra fields required for createsuperuser

    objects = CustomUserManager()

    def __str__(self):
        return self.email
