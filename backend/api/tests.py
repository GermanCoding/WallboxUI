import asyncio
import contextlib
import datetime
import io
import json
from unittest import mock

from django.contrib.auth import get_user_model
from django.test import TestCase
from django.utils import timezone
from rest_framework.test import APIClient

from api.management.commands import wallboxIO
from api.measurements import MeasurementRecorder
from api.models import ChargeSession, Measurement, MeasurementSeries, RFIDToken, Wallbox
from api.views import ChargeSessionList

SERIAL = "12345678"
START = datetime.datetime(2027, 1, 1, 12, 0, tzinfo=datetime.timezone.utc)


def charging_status(current=16000, voltage=230, serial=SERIAL, power=11000000):
    return {
        "ID": "3", "U1": voltage, "U2": voltage, "U3": voltage, "I1": current, "I2": current, "I3": current,
        "P": power, "PF": 1000, "E pres": 1000, "E total": 100000, "Serial": serial, "Sec": 1000,
    }


def session_report(session_id=7, ended=0, reason=0, report_id=100):
    return {
        "ID": str(report_id), "Session ID": session_id, "Curr HW": 16000, "E start": 99000, "E pres": 1000,
        "started[s]": 500, "ended[s]": ended, "started": "500", "ended": str(ended), "reason": reason, "timeQ": 0,
        "RFID tag": "0" * 16, "RFID class": "0" * 20, "Serial": SERIAL, "Sec": 1000,
    }


class FakeSocket:
    """Simulates a wallbox. Messages in "unsolicited" are delivered before the response to the given command."""

    def __init__(self, state=3, session=None, unsolicited=None):
        self.queue = []
        self.unsolicited = unsolicited or {}
        self.responses = {
            b"i": {"Firmware": "test"},
            b"report 1": {"ID": "1", "Product": "P30", "Serial": SERIAL, "Firmware": "test", "timeQ": 0, "Sec": 1000},
            b"report 2": {"ID": "2", "State": state, "Plug": 7, "Serial": SERIAL, "Sec": 1000},
            b"report 3": charging_status(),
            b"report 100": session or session_report(),
            b"report 101": {"ID": "101", "Session ID": -1},
        }

    def sendto(self, message):
        if message in self.unsolicited:
            self.queue.append(self.unsolicited[message])
        self.queue.append(self.responses[message])

    async def recvfrom(self):
        if not self.queue:
            await asyncio.sleep(3600)
        return json.dumps(self.queue.pop(0)).encode(), wallboxIO.DESTINATION

    def close(self):
        pass


class RecorderTest(TestCase):
    def setUp(self):
        self.recorder = MeasurementRecorder()

    async def record(self, seconds, session_id=7, **kwargs):
        await self.recorder.record(charging_status(**kwargs), session_id, START + datetime.timedelta(seconds=seconds))

    async def stored(self, field="phase1_current", **filters):
        return [(int((m.timestamp - START).total_seconds()), getattr(m, field))
                async for m in Measurement.objects.filter(**filters).order_by("timestamp")]

    async def test_raw_units(self):
        await self.record(0, current=15990, voltage=231, power=11081000)
        measurement = await Measurement.objects.select_related("series").aget()
        self.assertEqual((measurement.series.wallbox_id, measurement.series.sessionID), (SERIAL, 7))
        self.assertEqual((measurement.phase3_current, measurement.phase3_voltage, measurement.power),
                         (15990, 231, 11081000))

    async def test_constant_values_are_merged(self):
        for i in range(10):
            await self.record(i * 30, current=16000 + i * 10, voltage=230 + i % 2, power=i)
        self.assertEqual(await self.stored(), [(0, 16000), (270, 16090)])
        self.assertEqual(await self.stored("power"), [(0, 0), (270, 9)])

    async def test_jump_keeps_both_edges(self):
        for i in range(10):
            await self.record(i * 30, current=16000 if i < 5 else 0)
        self.assertEqual(await self.stored(), [(0, 16000), (120, 16000), (150, 0), (270, 0)])

    async def test_slow_drift(self):
        for i in range(9):
            await self.record(i * 30, current=16000 - i * 50)
        self.assertEqual(await self.stored(), [(0, 16000), (60, 15900), (120, 15800), (180, 15700), (240, 15600)])

    async def test_voltage_change(self):
        for i, voltage in enumerate([230, 231, 231, 233, 233]):
            await self.record(i * 30, voltage=voltage)
        self.assertEqual(await self.stored("phase1_voltage"), [(0, 230), (60, 231), (90, 233), (120, 233)])

    async def test_change_of_single_phase(self):
        await self.record(0)
        await self.recorder.record({**charging_status(), "I3": 0}, 7, START + datetime.timedelta(seconds=30))
        await self.recorder.record({**charging_status(), "I3": 0}, 7, START + datetime.timedelta(seconds=60))
        self.assertEqual(await self.stored("phase3_current"), [(0, 16000), (30, 0), (60, 0)])

    async def test_long_constant_stretch_has_regular_measurements(self):
        for i in range(121):
            await self.record(i * 30)
        stored = await self.stored()
        self.assertEqual(stored, [(i * 300, 16000) for i in range(13)])

    async def test_idle_interval_and_outage(self):
        # Slightly slower than MAX_MERGE_DURATION, then offline for a while
        times = [0, 301, 602, 5000, 5301]
        for seconds in times:
            await self.record(seconds, current=0)
        self.assertEqual([seconds for seconds, _ in await self.stored()], times)

    async def test_clock_adjusted_backwards(self):
        for seconds in [0, 30, -100, -70]:
            await self.record(seconds)
        self.assertEqual([seconds for seconds, _ in await self.stored()], [-100, -70, 0, 30])

    async def test_restart_continues_series(self):
        await self.record(0)
        await self.record(30)
        self.recorder = MeasurementRecorder()
        await self.record(60)
        await self.record(90)
        self.assertEqual([seconds for seconds, _ in await self.stored()], [0, 30, 60, 90])
        self.assertEqual(await MeasurementSeries.objects.acount(), 1)

    async def test_sessions_are_not_merged(self):
        await self.record(0, session_id=7)
        await self.record(30, session_id=8)
        await self.record(60, session_id=8)
        self.assertEqual(len(await self.stored(series__sessionID=7)), 1)
        self.assertEqual(len(await self.stored(series__sessionID=8)), 2)

    async def test_same_session_id_on_multiple_wallboxes(self):
        await self.record(0)
        await self.record(30, serial="87654321")
        self.assertEqual(len(await self.stored(series__wallbox=SERIAL)), 1)
        self.assertEqual(len(await self.stored(series__wallbox="87654321")), 1)


@mock.patch.object(wallboxIO, "MIN_WAIT", 0)
class CommunicatorTest(TestCase):
    async def probe(self, comm):
        output = io.StringIO()
        with contextlib.redirect_stdout(output):
            await comm.probe()
        return output.getvalue()

    async def test_records_running_session(self):
        comm = wallboxIO.WallboxCommunicator(FakeSocket())
        await self.probe(comm)
        self.assertEqual(await Measurement.objects.filter(series__sessionID=7).acount(), 1)

    async def test_ignores_ended_and_missing_sessions(self):
        for session in [session_report(ended=900, reason=1), session_report(ended=900, reason=0),
                        session_report(session_id=0), session_report(session_id=-1)]:
            with self.subTest(session=session):
                comm = wallboxIO.WallboxCommunicator(FakeSocket(state=2, session=session))
                await self.probe(comm)
                self.assertFalse(comm.session_active)
                self.assertFalse(await MeasurementSeries.objects.aexists())

    async def test_probe_interval(self):
        ended = session_report(ended=900, reason=1)
        for state, session, expected in [(3, None, 30), (2, None, 300), (5, None, 300), (1, ended, 3600)]:
            with self.subTest(state=state):
                comm = wallboxIO.WallboxCommunicator(FakeSocket(state=state, session=session))
                await self.probe(comm)
                self.assertEqual(comm.probe_interval(), expected)

    async def test_state_change_during_probe(self):
        for command in [b"i", b"report 100"]:
            for message, expected in [({"State": 3}, True), ({"Plug": 7}, True), ({"E pres": 1234}, False)]:
                with self.subTest(command=command, message=message):
                    sock = FakeSocket(unsolicited={command: message})
                    comm = wallboxIO.WallboxCommunicator(sock)
                    await self.probe(comm)
                    self.assertEqual(comm.missed_state_change, expected)
                    sock.unsolicited = {}
                    await self.probe(comm)
                    self.assertFalse(comm.missed_state_change)

    async def test_log_only_contains_changes(self):
        sock = FakeSocket()
        comm = wallboxIO.WallboxCommunicator(sock)
        self.assertIn('"Firmware": "test"', await self.probe(comm))
        for response in sock.responses.values():
            response["Sec"] = 1030
        self.assertEqual(await self.probe(comm), "")
        sock.responses[b"report 3"] = {**sock.responses[b"report 3"], "I1": 0}
        self.assertEqual(await self.probe(comm), "Charging status changed: I1: 16000 -> 0\n")


class ApiTest(TestCase):
    def setUp(self):
        self.client = APIClient()
        self.client.force_authenticate(get_user_model().objects.create_user("test"))
        self.wallbox = Wallbox.objects.create(serial=SERIAL)
        other = Wallbox.objects.create(serial="87654321")
        token = RFIDToken.objects.create(tokenID="1", tokenClass="1")
        for session_id in [7, 8]:
            ChargeSession.objects.create(
                sessionID=session_id, hardwareCurrentLimit=16000, energyMeterAtStart=0, chargedEnergy=0,
                started=START, ended=timezone.now(), token=token, wallboxSerial=self.wallbox)
        # Session 8 has measurements on another wallbox only
        for wallbox, session_id in [(self.wallbox, 7), (other, 8)]:
            series = MeasurementSeries.objects.create(wallbox=wallbox, sessionID=session_id)
            for minutes in [2, 0, 1]:
                Measurement.objects.create(
                    series=series, timestamp=START + datetime.timedelta(minutes=minutes), power=minutes,
                    phase1_current=1, phase2_current=2, phase3_current=3,
                    phase1_voltage=4, phase2_voltage=5, phase3_voltage=6)

    def test_requires_authentication(self):
        response = APIClient().get(f"/api/measurements/{SERIAL}/7/")
        self.assertEqual(response.status_code, 401)

    def test_measurements(self):
        response = self.client.get(f"/api/measurements/{SERIAL}/7/")
        self.assertEqual(response.status_code, 200)
        self.assertEqual([m["power"] for m in response.json()], [0, 1, 2])
        self.assertEqual(set(response.json()[0]), {
            "timestamp", "power", "phase1_current", "phase2_current", "phase3_current",
            "phase1_voltage", "phase2_voltage", "phase3_voltage"})

    def test_no_measurements(self):
        for path in [f"{SERIAL}/8", f"{SERIAL}/999", "unknown/7"]:
            response = self.client.get(f"/api/measurements/{path}/")
            self.assertEqual((response.status_code, response.json()), (200, []))

    def test_session_list_has_measurements(self):
        response = self.client.get("/api/charge_sessions/list/")
        self.assertEqual({s["sessionID"]: s["hasMeasurements"] for s in response.json()}, {7: True, 8: False})


class ChargeSessionListTest(TestCase):
    URL = "/api/charge_sessions/list/"

    def setUp(self):
        self.client = APIClient()
        self.client.force_authenticate(get_user_model().objects.create_user("test"))
        wallbox = Wallbox.objects.create(serial=SERIAL)
        # Sorted by what is displayed: "1/1", "Anna", "Zoe"
        self.tokens = [RFIDToken.objects.create(tokenID=str(i), tokenClass="1", name=name)
                       for i, name in [(3, "Zoe"), (1, ""), (2, "Anna")]]
        # Durations in minutes, deliberately not in the order of the session IDs
        for session_id, minutes in enumerate([30, 600, 90, 30, 30, 100, 5], start=1):
            started = START + datetime.timedelta(days=session_id)
            ChargeSession.objects.create(
                sessionID=session_id, hardwareCurrentLimit=16000, energyMeterAtStart=0, chargedEnergy=minutes * 100,
                started=started, ended=started + datetime.timedelta(minutes=minutes),
                token=self.tokens[session_id % 3], wallboxSerial=wallbox)

    def get_ids(self, **params):
        response = self.client.get(self.URL, params)
        self.assertEqual(response.status_code, 200)
        data = response.json()
        return [s["sessionID"] for s in (data["results"] if "page_size" in params else data)]

    def test_everything_without_page_size(self):
        self.assertEqual(self.get_ids(), [7, 6, 5, 4, 3, 2, 1])

    def test_pages(self):
        for page, expected in [(1, [7, 6, 5]), (2, [4, 3, 2]), (3, [1])]:
            with self.subTest(page=page):
                response = self.client.get(self.URL, {"page_size": 3, "page": page}).json()
                self.assertEqual(response["count"], 7)
                self.assertEqual([s["sessionID"] for s in response["results"]], expected)
        self.assertEqual(self.client.get(self.URL, {"page_size": 3, "page": 4}).status_code, 404)

    def test_empty(self):
        ChargeSession.objects.all().delete()
        response = self.client.get(self.URL, {"page_size": 3, "page": 1})
        self.assertEqual((response.status_code, response.json()["count"], response.json()["results"]), (200, 0, []))

    def test_ordering(self):
        for ordering, expected in [
            ("started", [1, 2, 3, 4, 5, 6, 7]),
            ("duration", [7, 5, 4, 1, 3, 6, 2]),
            ("-duration", [2, 6, 3, 5, 4, 1, 7]),
            ("chargedEnergy", [7, 5, 4, 1, 3, 6, 2]),
            ("tokenName", [7, 4, 1, 5, 2, 6, 3]),
            ("-tokenName,started", [3, 6, 2, 5, 1, 4, 7]),
            ("token__name", [7, 6, 5, 4, 3, 2, 1]),
        ]:
            with self.subTest(ordering=ordering):
                self.assertEqual(self.get_ids(ordering=ordering), expected)

    def test_all_ordering_fields(self):
        for field in ChargeSessionList.ordering_fields:
            with self.subTest(field=field):
                self.assertEqual(len(self.get_ids(ordering=field, page_size=3)), 3)

    def test_pages_are_disjoint_if_values_are_equal(self):
        ids = [i for page in range(1, 8) for i in self.get_ids(ordering="stopReason", page_size=1, page=page)]
        self.assertEqual(ids, [7, 6, 5, 4, 3, 2, 1])

    def test_filters_apply_to_count(self):
        response = self.client.get(self.URL, {"page_size": 1, "tokens": self.tokens[0].id}).json()
        self.assertEqual((response["count"], [s["sessionID"] for s in response["results"]]), (2, [6]))

    def test_query_count(self):
        with self.assertNumQueries(1):
            self.get_ids()
        with self.assertNumQueries(2):
            self.get_ids(page_size=5)
