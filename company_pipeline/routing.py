from django.urls import re_path

from . import consumers

websocket_urlpatterns = [
    # Global stream for ALL pipeline item events
    # ws://<host>/ws/pipeline-items/
    re_path(
        r"ws/pipeline-items/$",
        consumers.PipelineGlobalConsumer.as_asgi(),
        name="ws-pipeline-items",
    ),
]
