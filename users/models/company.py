import uuid

from django.contrib.postgres.indexes import GinIndex
from django.contrib.postgres.search import SearchVectorField
from django.db import models
from django.conf import settings
from django_ckeditor_5.fields import CKEditor5Field

from storages.backends.s3boto3 import S3Boto3Storage

from users.models.userFile import FileUpload  # import FileUpload
from core.history_mixin import TrackHistoryMixin



class EmailTemplate(TrackHistoryMixin):
    name = models.CharField(max_length=150, unique=True)
    subject = models.CharField(max_length=200)
    is_active = models.BooleanField(default=False)
    body = models.TextField("Body")


    def save(self, *args, **kwargs):
        if self.is_active:
            # deactivate all others
            EmailTemplate.objects.exclude(pk=self.pk).update(is_active=False)
        super().save(*args, **kwargs)


class Company(TrackHistoryMixin):
    id = models.UUIDField(primary_key=True, default=uuid.uuid4, editable=False)
    
    # Link back to file & user
    file = models.ForeignKey(FileUpload, on_delete=models.CASCADE, related_name="companies")
    user = models.ForeignKey(settings.AUTH_USER_MODEL, on_delete=models.CASCADE, related_name="companies")

    sr = models.IntegerField(null=True, blank=True)
    target_name = models.CharField(max_length=255, null=True, blank=True)  # "Target Name"
    lead_date = models.DateField(null=True, blank=True)
    bucket = models.CharField(max_length=120, null=True, blank=True)
    finder = models.CharField(max_length=120, null=True, blank=True)
    website = models.URLField(null=True, blank=True)
    contact_designation = models.CharField(max_length=120, null=True, blank=True)  # "Contact  Designation"
    sector = models.CharField(max_length=120, null=True, blank=True)
    contact_person = models.CharField(max_length=120, null=True, blank=True)  # "Name"
    phone = models.CharField(max_length=50, null=True, blank=True)  # "Phone Number"
    email = models.EmailField(null=True, blank=True)
    industry = models.CharField(max_length=120, null=True, blank=True)
    hq_location = models.CharField(max_length=255, null=True, blank=True)  # "Region/Country"
    business_overview = models.TextField(null=True, blank=True)
    latest_available_revenue_usd = models.DecimalField(max_digits=16, decimal_places=2, null=True, blank=True)
    revenue_growth_pct = models.DecimalField(max_digits=6, decimal_places=2, null=True, blank=True)
    ebitda_usd = models.DecimalField(max_digits=16, decimal_places=2, null=True, blank=True)
    ebitda_margin_pct = models.DecimalField(max_digits=6, decimal_places=2, null=True, blank=True)
    latest_pmv_musd = models.DecimalField(max_digits=16, decimal_places=2, null=True, blank=True)
    spac_readiness = models.CharField(max_length=120, null=True, blank=True)
    partnercap_readiness = models.CharField(max_length=120, null=True, blank=True)
    introact_readiness = models.CharField(max_length=120, null=True, blank=True)
    sources_references = models.TextField(null=True, blank=True)
    comment = models.TextField(null=True, blank=True)
    capital_required = models.CharField(null=True, blank=True)

    is_validated = models.BooleanField(default=False)

    search_text = SearchVectorField(null=True, editable=False)

    # Keep everything unexpected
    extra_data = models.JSONField(default=dict, blank=True)

    def __str__(self):
        return f"{self.target_name} - ({self.is_validated})"

    class Meta:
        indexes = [
            # GIN index on the vector
            GinIndex(fields=["search_text"]),
        ]




class CompanyNote(TrackHistoryMixin):
    id = models.UUIDField(primary_key=True, default=uuid.uuid4, editable=False)
    company = models.ForeignKey(Company, on_delete=models.CASCADE, related_name="company_notes")
    body = models.TextField()
    created_at = models.DateTimeField(auto_now_add=True)

    class Meta:
        ordering = ["-created_at"]


class CompanyAttachment(TrackHistoryMixin):
    id = models.UUIDField(primary_key=True, default=uuid.uuid4, editable=False)
    company = models.ForeignKey(Company, on_delete=models.CASCADE, related_name="company_attachments")
    file = models.FileField(upload_to="company_attachments/",storage=S3Boto3Storage(), null=True, blank=True)
    title = models.CharField(max_length=255, null=True, blank=True)

    created_at = models.DateTimeField(auto_now_add=True)

    class Meta:
        ordering = ["-created_at"]
