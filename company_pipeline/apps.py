from django.apps import AppConfig


class CompanyPipelineConfig(AppConfig):
    default_auto_field = 'django.db.models.BigAutoField'
    name = 'company_pipeline'

    def ready(self):
        from . import signals #noqa
