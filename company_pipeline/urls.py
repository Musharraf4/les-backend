from django.urls import path
from rest_framework.routers import DefaultRouter
from .views import PipelineViewSet, GlobalConfigView
from .views.ai_calling import AiCallTrackRedirectView, AiCallSessionInitView, AiCallSessionAttachView, \
    AiCallLinkTransitionApi, CompanyDynamicVariableView, AiCallStatusView, AiCallMarkFailedView
from .views.dashboard import GlobalDashboardStatsView
from .views.pipeline_item import PipelineItemViewSet
from .views.reports import GlobalReportsCallStats
from .views.score_link import CompanyScoreTrackRedirectView
from .webhooks.sendgrid import SendGridEventsView
from .webhooks.vapi import VapiWebhookApi
from .webhooks.eleven_labs import ElevenLabsWebhookApi

router = DefaultRouter()
router.register(r"pipelines", PipelineViewSet, basename="pipelines")

router.register(r"pipeline-items", PipelineItemViewSet, basename="pipeline-items")
router.register("config/template", GlobalConfigView, basename="global-config")

urlpatterns = [
    path("sendgrid/webhook/", SendGridEventsView.as_view(), name="sendgrid-webhook"),

    path("ai-call/t/<str:token>/", AiCallTrackRedirectView.as_view(), name="ai_call_track_redirect"),
    path("ai-call/transition/<str:token>/", AiCallLinkTransitionApi.as_view(),name="ai-call-transition"),
    path("ai-call/<str:token>/variables/", CompanyDynamicVariableView.as_view(), name="ai_call_financials"),
    path("ai-call/failed/<str:token>/", AiCallMarkFailedView.as_view(), name="ai-call-mark-failed"),

    path("ai-call/session/init", AiCallSessionInitView.as_view(), name="ai_call_session_init"),
    path("ai-call/session/attach", AiCallSessionAttachView.as_view(), name="ai_call_session_attach"),
    path('ai-call/<str:token>/status', AiCallStatusView.as_view(), name='ai_call_status'),

    path("ai-call/webhook/vapi", VapiWebhookApi.as_view(), name="ai_call_webhook"),
    path("ai-call/webhook/el", ElevenLabsWebhookApi.as_view(), name="ai_call_webhook"),
    path("dashboard/global/", GlobalDashboardStatsView.as_view(), name="company-dashboard-global"),
    path("reports/global/", GlobalReportsCallStats.as_view(),name="dashboard-performance"),
    path("score/track/<str:token>/", CompanyScoreTrackRedirectView.as_view(),
                       name="company-score-track"),

              ] + router.urls
