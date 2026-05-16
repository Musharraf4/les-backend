from django.contrib import admin
from .models import (Pipeline, PipelineItem, PipelineTransition, PipelineStage, StageTemplate, EmailBatch, GlobalConfig,
                     AiCallLink, AiCallSession, StepTemplate, PipelineStep, CompanyCallScore, CompanyScoreLink)

from .admins.scoring import AiCallSessionAdmin, CompanyCallScoreAdmin, AiCallLinkAdmin, CompanyScoreLinkAdmin


# Register your models here.

admin.site.register(Pipeline)
admin.site.register(PipelineStage)
admin.site.register(PipelineItem)
admin.site.register(PipelineTransition)
admin.site.register(StageTemplate)
admin.site.register(EmailBatch)
admin.site.register(GlobalConfig)
admin.site.register(AiCallSession, AiCallSessionAdmin)
admin.site.register(AiCallLink, AiCallLinkAdmin)
admin.site.register(StepTemplate)
admin.site.register(PipelineStep)
admin.site.register(CompanyCallScore, CompanyCallScoreAdmin)
admin.site.register(CompanyScoreLink, CompanyScoreLinkAdmin)
