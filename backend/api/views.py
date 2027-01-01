import datetime

from django import forms
from django.db.models import DurationField, Exists, ExpressionWrapper, F, OuterRef, Value
from django.db.models.functions import Coalesce, Concat, NullIf
from django.utils.timezone import get_current_timezone
from rest_framework import generics, permissions, serializers
from rest_framework.authentication import BasicAuthentication
from knox.views import LoginView as KnoxLoginView

from api.models import ChargeSession, Wallbox, RFIDToken, Measurement, MeasurementSeries
from api.pagination import OptionalPagination, StableOrderingFilter
from api.serializers import ChargeSessionSerializer, WallboxSerializer, RFIDSerializer, MeasurementSerializer


def validate(params, param_name, field_type, *args, **kwargs):
    field = field_type(*args, **kwargs)
    cleaned = field.clean(params.get(param_name))
    return cleaned


class LoginView(KnoxLoginView):
    authentication_classes = [BasicAuthentication]


class ChargeSessionList(generics.ListAPIView):
    """
    Retrieve a list of all charge sessions, newest first.
    Use page_size and page to only retrieve a part of it, and ordering to sort by one or more of the ordering_fields
    (separated by commas, prefix with - for descending order).
    """
    model = ChargeSession
    serializer_class = ChargeSessionSerializer
    permission_classes = [permissions.IsAuthenticated]
    pagination_class = OptionalPagination
    filter_backends = [StableOrderingFilter]
    ordering_fields = [
        'sessionID', 'started', 'ended', 'duration', 'energyMeterAtStart', 'chargedEnergy', 'hardwareCurrentLimit',
        'stopReason', 'tokenName', 'wallboxSerial',
    ]

    def get_queryset(self):
        series = MeasurementSeries.objects.filter(wallbox=OuterRef('wallboxSerial'), sessionID=OuterRef('sessionID'))
        queryset = ChargeSession.objects.select_related('token').annotate(hasMeasurements=Exists(series)).alias(
            # Only used for sorting
            duration=ExpressionWrapper(F('ended') - F('started'), output_field=DurationField()),
            # Same as RFIDToken.__str__
            tokenName=Coalesce(NullIf('token__name', Value('')),
                               Concat('token__tokenID', Value('/'), 'token__tokenClass')),
        )
        try:
            not_before = validate(self.request.query_params, 'not_before', forms.DateField, required=False,
                                  localize=True)
            not_after = validate(self.request.query_params, 'not_after', forms.DateField, required=False)
            tokens = validate(self.request.query_params, 'tokens', forms.CharField, required=False, localize=True)
        except forms.ValidationError as e:
            raise serializers.ValidationError(e.message)
        if not_before:
            not_before = datetime.datetime.combine(not_before, datetime.time.min, tzinfo=get_current_timezone())
            queryset = queryset.filter(started__gte=not_before)
        if not_after:
            not_after = datetime.datetime.combine(not_after, datetime.time.max, tzinfo=get_current_timezone())
            queryset = queryset.filter(started__lt=not_after)
        if tokens:
            tokens = tokens.split(',')
            try:
                tokens = [int(token) for token in tokens]
            except ValueError:
                raise serializers.ValidationError('tokens must be an integer list')
            queryset = queryset.filter(token__in=tokens)
        return queryset


class MeasurementList(generics.ListAPIView):
    """
    Retrieve everything measured during a (running or finished) charge session, oldest first.
    The list is empty if nothing was recorded, which is not an error.
    """
    model = Measurement
    serializer_class = MeasurementSerializer
    permission_classes = [permissions.IsAuthenticated]

    def get_queryset(self):
        return Measurement.objects.filter(
            series__wallbox=self.kwargs['serial'],
            series__sessionID=self.kwargs['session_id'],
        ).order_by('timestamp')


class WallboxList(generics.ListAPIView):
    """
    Retrieve the current status of all known wallboxes.
    """
    model = Wallbox
    serializer_class = WallboxSerializer
    queryset = Wallbox.objects.all()
    permission_classes = [permissions.IsAuthenticated]


class RFIDTokenList(generics.ListAPIView):
    """
    Retrieve the current list of all RFID tokens.
    """
    model = RFIDToken
    serializer_class = RFIDSerializer
    queryset = RFIDToken.objects.all()
    permission_classes = [permissions.IsAuthenticated]
