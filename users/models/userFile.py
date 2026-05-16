import uuid
from django.db import models
from django.conf import settings
from simple_history.models import HistoricalRecords
from storages.backends.s3boto3 import S3Boto3Storage

class FileUpload(models.Model):
    id = models.UUIDField(primary_key=True, default=uuid.uuid4, editable=False)
    user = models.ForeignKey(settings.AUTH_USER_MODEL, on_delete=models.CASCADE, related_name="uploads")
    file = models.FileField(storage=S3Boto3Storage(), upload_to="uploads/")
    uploaded_at = models.DateTimeField(auto_now_add=True)
    pipeline_created = models.BooleanField(default=False)
    history = HistoricalRecords()
    
    def __str__(self):
        return self.file.name
