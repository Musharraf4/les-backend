from django.db import models


class PipelineItemQuerySet(models.QuerySet):
    def active(self):
        return self.filter(is_archived=False)

    def archived(self):
        return self.filter(is_archived=True)


class ActivePipelineItemManager(models.Manager.from_queryset(PipelineItemQuerySet)):
    def get_queryset(self):
        # Default manager → only non-archived items
        return super().get_queryset().filter(is_archived=False)