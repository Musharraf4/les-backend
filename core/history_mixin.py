# core/models.py (or common/models.py)
from django.db import models
from simple_history.models import HistoricalRecords

class TrackHistoryMixin(models.Model):
    history = HistoricalRecords(inherit=True)

    class Meta:
        abstract = True
