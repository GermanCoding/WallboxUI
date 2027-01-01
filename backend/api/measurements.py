import datetime

from django.utils import timezone

from api.models import Measurement, MeasurementSeries, Wallbox

# Measurements that differ by no more than this are considered equal
CURRENT_TOLERANCE = 100  # Milliampere
VOLTAGE_TOLERANCE = 1  # Volt, this is also the resolution of the wallbox
# Store a new measurement after this time even if nothing changed. This allows to tell apart "nothing changed" from
# "nothing was recorded". Keep below MAX_GAP in frontend/src/measurements.js.
MAX_MERGE_DURATION = datetime.timedelta(minutes=5)

CURRENT_FIELDS = ['phase1_current', 'phase2_current', 'phase3_current']
VOLTAGE_FIELDS = ['phase1_voltage', 'phase2_voltage', 'phase3_voltage']
VALUE_FIELDS = CURRENT_FIELDS + VOLTAGE_FIELDS + ['power']


class MeasurementRecorder:
    """
    Stores measurements, but merges stretches of (nearly) constant values to save space: Only the first and the last
    measurement of such a stretch are kept. While a stretch is ongoing, its last measurement is moved forward in time
    instead of creating a new one. Sudden changes therefore keep their exact shape.

    The current stretch is only kept in memory. After a restart, a new one is started.
    """

    def __init__(self):
        self.series = None
        self.first = None
        # None if the stretch only has a single measurement so far
        self.last = None

    async def record(self, report, session_id, timestamp=None):
        """Store the measurements of a charging status (report 3) for the given, currently running session."""
        new = Measurement(
            timestamp=timestamp or timezone.now(),
            phase1_current=int(report['I1']),
            phase2_current=int(report['I2']),
            phase3_current=int(report['I3']),
            phase1_voltage=int(report['U1']),
            phase2_voltage=int(report['U2']),
            phase3_voltage=int(report['U3']),
            power=int(report['P']),
        )
        await self._select_series(report['Serial'], int(session_id))
        new.series = self.series

        if self._can_merge(self.first, new):
            if self.last is not None:
                self.last.timestamp = new.timestamp
                for field in VALUE_FIELDS:
                    setattr(self.last, field, getattr(new, field))
                await self.last.asave()
                return
            self.last = new
        elif self._can_merge(self.last, new):
            # The stretch got too long or drifted away from its start: Continue from its end
            self.first, self.last = self.last, new
        else:
            self.first, self.last = new, None
        await new.asave()

    async def _select_series(self, serial, session_id):
        if self.series is not None and (self.series.wallbox_id, self.series.sessionID) == (serial, session_id):
            return
        wallbox = await Wallbox.get_instance(serial)
        self.series, _ = await MeasurementSeries.objects.aget_or_create(wallbox=wallbox, sessionID=session_id)
        self.first = self.last = None

    @staticmethod
    def _can_merge(reference, new):
        if reference is None:
            return False
        # Negative if the system clock was adjusted
        if not datetime.timedelta(0) <= new.timestamp - reference.timestamp <= MAX_MERGE_DURATION:
            return False

        def within(fields, tolerance):
            return all(abs(getattr(reference, field) - getattr(new, field)) <= tolerance for field in fields)

        return within(CURRENT_FIELDS, CURRENT_TOLERANCE) and within(VOLTAGE_FIELDS, VOLTAGE_TOLERANCE)
