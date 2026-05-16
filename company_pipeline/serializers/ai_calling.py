# company_pipeline/serializers/ai_calling.py
from rest_framework import serializers

class SessionInitRequest(serializers.Serializer):
    token = serializers.CharField()
    client = serializers.DictField(required=False)

class SessionInitResponse(serializers.Serializer):
    ok = serializers.BooleanField()
    session_id = serializers.UUIDField()
    pipeline_item_id = serializers.UUIDField()
    company = serializers.DictField()

class SessionAttachRequest(serializers.Serializer):
    session_id = serializers.UUIDField()
    vapi_call_id = serializers.CharField()

class OkResponse(serializers.Serializer):
    ok = serializers.BooleanField()
    note = serializers.CharField(required=False)

class CompanyDynamicVariablesSerializer(serializers.Serializer):
    sales = serializers.DecimalField(max_digits=20, decimal_places=2, allow_null=True)
    expected_value = serializers.DecimalField(max_digits=20, decimal_places=2, allow_null=True)

