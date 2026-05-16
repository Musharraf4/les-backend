from django.db.models.signals import post_save, pre_save
from django.dispatch import receiver

from company_pipeline.models.scoring import CompanyCallScore
from company_pipeline.tasks.scorecard_pdf import generate_company_score_pdf

from .models import PipelineItem
# from .realtime import notify_pipeline_item_stage_change

@receiver(post_save, sender=CompanyCallScore)
def on_company_call_score_saved(sender, instance: CompanyCallScore, created, **kwargs):
    # Regenerate on each save (you can later restrict this if you want)
    if created:
        generate_company_score_pdf.delay(str(instance.pk))


# @receiver(pre_save, sender=PipelineItem)
# def pipeline_item_remember_old_stage(sender, instance: PipelineItem, **kwargs):
#     """
#     Before saving, remember the old stage id so we can compare later in post_save.
#     This will work for:
#       - manual saves
#       - transition_to_codes
#       - webhooks
#       - Celery tasks
#     """
#     if not instance.pk:
#         # New instance (create) → no previous stage
#         instance._old_stage_id = None
#     else:
#         try:
#             old = sender.objects.only("current_stage_id").get(pk=instance.pk)
#             instance._old_stage_id = old.current_stage_id
#         except sender.DoesNotExist:
#             instance._old_stage_id = None
#
#
# @receiver(post_save, sender=PipelineItem)
# def pipeline_item_notify_stage_change(sender, instance: PipelineItem, created: bool, **kwargs):
#     """
#     After saving, if current_stage changed, emit a websocket event.
#
#     Covers:
#       - creation of items (entering first stage)
#       - any stage change from any code path
#     """
#     old_id = getattr(instance, "_old_stage_id", None)
#     new_id = instance.current_stage_id
#
#     # No change? Do nothing.
#     if old_id == new_id:
#         return
#
#     # Decide event type
#     if created and new_id is not None:
#         event_type = "created"
#     else:
#         event_type = "stage_changed"
#
#     notify_pipeline_item_stage_change(
#         instance,
#         event_type=event_type,
#         previous_stage_id=old_id,
#     )
