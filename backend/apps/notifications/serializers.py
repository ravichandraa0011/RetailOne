from rest_framework import serializers


class NotificationMarkAllReadSerializer(serializers.Serializer):
    organization_id = serializers.UUIDField(required=False, allow_null=True)
