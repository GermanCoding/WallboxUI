import datetime
from django.utils import timezone

from rest_framework import serializers

from api.models import ChargeSession, RFIDToken, Wallbox, Measurement


class RFIDSerializer(serializers.ModelSerializer):
    class Meta:
        model = RFIDToken
        exclude = []


class ChargeSessionSerializer(serializers.ModelSerializer):
    token = RFIDSerializer()
    hasMeasurements = serializers.BooleanField(read_only=True)

    class Meta:
        model = ChargeSession
        exclude = []


class MeasurementSerializer(serializers.ModelSerializer):
    class Meta:
        model = Measurement
        exclude = ['id', 'series']


class WallboxSerializer(serializers.ModelSerializer):
    uptime = serializers.SerializerMethodField()
    currentToken = RFIDSerializer()

    class Meta:
        model = Wallbox
        exclude = []

    def get_uptime(self, obj):
        return int(obj.uptime.total_seconds()) + int((timezone.now() - obj.lastUpdated).total_seconds())
