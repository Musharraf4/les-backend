# users/api/company_children.py  (Option B)
from django.db import transaction
from rest_framework import viewsets, status, mixins
from rest_framework.permissions import IsAuthenticated
from rest_framework.response import Response
from rest_framework.parsers import JSONParser, MultiPartParser, FormParser
from django.shortcuts import get_object_or_404

from ..permissions import IsAnalystOrSuperuser
from users.models.company import Company, EmailTemplate
from users.models import CompanyNote, CompanyAttachment
from users.serializers.companySerializer import CompanyNoteSerializer, CompanyAttachmentSerializer, CompanySerializer, \
    EmailTemplateSerializer


class CompanyViewSet(mixins.RetrieveModelMixin,
                     mixins.UpdateModelMixin,
                     viewsets.GenericViewSet):

    serializer_class = CompanySerializer
    permission_classes = [IsAuthenticated]
    lookup_field = "pk"  # UUID field is the pk already

    def get_queryset(self):
        # Owners see only their companies; staff see all
        qs = (Company.objects
              .select_related("file", "user")
              .prefetch_related("company_notes", "company_attachments"))
        user = self.request.user
        if user.is_staff or user.is_superuser:
            return qs
        return qs.filter(user=user)

    @transaction.atomic
    def update(self, request, *args, **kwargs):
        """
        Full update (PUT) — wraps in a transaction for safety.
        """
        return super().update(request, *args, **kwargs)

    @transaction.atomic
    def partial_update(self, request, *args, **kwargs):
        """
        Partial update (PATCH) — wraps in a transaction for safety.
        """
        return super().partial_update(request, *args, **kwargs)


class CompanyNoteViewSet(viewsets.ModelViewSet):
    queryset = CompanyNote.objects.all()
    serializer_class = CompanyNoteSerializer
    permission_classes = [IsAnalystOrSuperuser]
    parser_classes = [JSONParser]

    def get_queryset(self):
        qs = super().get_queryset()
        company_id = self.request.query_params.get("company")
        if not company_id:
            return qs.none()  # force explicit company filter
        # enforce ownership
        company = get_object_or_404(Company, id=company_id)
        if not self.request.user.is_superuser and company.user_id != self.request.user.id:
            return qs.none()
        return qs.filter(company_id=company_id)

    def perform_create(self, serializer):
        company_id = self.request.data.get("company")
        company = get_object_or_404(Company, id=company_id)
        if not self.request.user.is_superuser and company.user_id != self.request.user.id:
            raise PermissionError("Not allowed")
        serializer.save(company=company)


class CompanyAttachmentViewSet(viewsets.ModelViewSet):
    queryset = CompanyAttachment.objects.all()
    serializer_class = CompanyAttachmentSerializer
    permission_classes = [IsAnalystOrSuperuser]
    parser_classes = [MultiPartParser, FormParser, JSONParser]

    def get_queryset(self):
        qs = super().get_queryset()
        company_id = self.request.query_params.get("company")
        if not company_id:
            return qs.none()
        company = get_object_or_404(Company, id=company_id)
        if not self.request.user.is_superuser and company.user_id != self.request.user.id:
            return qs.none()
        return qs.filter(company_id=company_id)

    def perform_create(self, serializer):
        company_id = self.request.data.get("company")
        company = get_object_or_404(Company, id=company_id)
        if not self.request.user.is_superuser and company.user_id != self.request.user.id:
            raise PermissionError("Not allowed")
        serializer.save(company=company)



class EmailTemplateViewSet(viewsets.ModelViewSet):
    queryset = EmailTemplate.objects.all().order_by("id")
    serializer_class = EmailTemplateSerializer
