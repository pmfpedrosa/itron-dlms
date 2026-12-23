"""Synthetic snapshots match the structure observed in the private AceVision capture."""

from unittest.mock import MagicMock
import time

import pytest
from gurux_dlms import GXByteBuffer, GXDLMSClient, GXDLMSException
from gurux_dlms.GXDLMS import GXDLMS
from gurux_dlms.GXDLMSSettings import GXDLMSSettings
from gurux_dlms.enums import ErrorCode, InterfaceType, ObjectType

from dlms_under_test.client import MeterClient, MeterError, Session, reading_rows
from dlms_under_test.model import MeterSettings, scalar_value, sensor_metadata
from dlms_under_test.sl7000 import GROUPS, GroupDecodeError, decode_group

POWER = "1.1.98.128.3.255"
PHASE = "1.1.98.128.4.255"
ENERGY = "255.255.98.133.2.255"


def column(obis="1.1.1.7.0.255", raw=123450, exponent=-1, unit=27):
    return [bytes(map(int, obis.split("."))), raw, [exponent, unit]]


def buffer(*columns):
    return [list(columns or [column()])]


def run_locally(client, fake):
    client._run = lambda operation, budget: operation(fake)


def discovered(container=POWER, snapshot=None):
    fake = MagicMock()
    fake.read.side_effect = lambda obj, attr: (snapshot or buffer()) if obj.logicalName == container else []
    return MeterClient._discover_grouped(fake), fake


def test_real_gurux_decoding_of_nested_snapshot():
    # Array[1] -> structure[1] -> structure[OBIS, uint32, structure[int8, enum]].
    encoded = bytes.fromhex("01010201020309060101010700ff060001e23a02020fff161b")
    value = GXDLMSClient.getValue(GXByteBuffer(encoded), False)
    row = decode_group(value, POWER)[0]
    assert row["obis"] == "1.1.1.7.0.255"
    assert row["raw"] == 123450
    assert row["scaler"] == 0.1
    assert row["unit"] == 27


def test_real_hdlc_segmented_group_response_and_receiver_ready():
    settings = MeterSettings.from_dict({})
    session = Session(settings, time.monotonic() + 10)
    peer = GXDLMSSettings(True, None)
    peer.interfaceType = InterfaceType.HDLC
    peer.clientAddress, peer.serverAddress = 7, 139
    peer.hdlc.maxInfoTX = 32
    # Two synthetic columns force several HDLC segments. The peer sends successive
    # N(S) values and acknowledges the same request, including receiver-ready turns.
    data = GXByteBuffer(bytes.fromhex(
        "e6e700c401c10001010202"
        "020309060101010700ff060001e23a02020fff161b"
        "020309060101020700ff060000000002020fff161b"
    ))
    frames = []
    while data.available():
        control = 0x30 | ((len(frames) % 8) << 1)
        frames.append(GXDLMS.getHdlcFrame(peer, control, data))

    class PeerSocket:
        def __init__(self):
            self.pending = bytearray(b"".join(frames))
            self.sent = []

        def settimeout(self, _):
            pass

        def sendall(self, value):
            self.sent.append(value)

        def recv(self, _):
            chunk = self.pending[:7]
            del self.pending[:7]
            return chunk

    session.sock = PeerSocket()
    decoded = decode_group(session.exchange(b"synthetic_request").value, POWER)
    assert len(decoded) == 2
    assert decoded[0]["raw"] == 123450
    assert decoded[1]["raw"] == 0
    assert len(session.sock.sent) == len(frames)  # Initial read + receiver-ready frames.


def test_gateway_lock_shared_between_modes_but_not_independent_meter_ips():
    first = MeterClient(MeterSettings.from_dict({"host": "192.0.2.1"}))
    same_gateway = MeterClient(MeterSettings.from_dict({"host": "192.0.2.1", "physical_server": 17,
                                                      "discovery_mode": "sl7000_grouped"}))
    other_gateway = MeterClient(MeterSettings.from_dict({"host": "192.0.2.2"}))
    assert first._lock is same_gateway._lock
    assert first._lock is not other_gateway._lock


def test_discovery_uses_known_profile_buffers_not_association_view():
    catalog, fake = discovered()
    fake.client.getObjectsRequest.assert_not_called()
    assert fake.read.call_count == len(GROUPS)
    assert all(call.args[0].objectType == ObjectType.PROFILE_GENERIC and call.args[1] == 2
               for call in fake.read.call_args_list)
    rows = reading_rows(catalog)
    assert len(rows) == 1
    row = rows[0]
    assert row["container_obis"] == POWER
    assert row["obis"] == "1.1.1.7.0.255"
    assert row["class_id"] == 7
    assert "raw" not in row  # Values are not persisted in HA config entries.
    assert scalar_value(123450, row) == 12345


def test_unavailable_group_does_not_hide_working_groups():
    fake = MagicMock()
    fake.read.side_effect = lambda obj, attr: (
        buffer() if obj.logicalName == POWER else (_ for _ in ()).throw(GXDLMSException(ErrorCode.UNDEFINED_OBJECT))
    )
    catalog = MeterClient._discover_grouped(fake)
    assert len(reading_rows(catalog)) == 1
    assert next(item for item in catalog if item["obis"] == ENERGY)["discovery_error"] == "access_error_4"


def test_no_readable_groups_is_an_actionable_discovery_failure():
    fake = MagicMock()
    fake.read.side_effect = GXDLMSException(ErrorCode.READ_WRITE_DENIED)
    with pytest.raises(MeterError, match="No supported"):
        MeterClient._discover_grouped(fake)


@pytest.mark.parametrize("snapshot", [
    [], [[], []], [123], [[[]]], [[column()[:2]]],
    [[column() + [0]]], [[column(raw="bad")]], [[column(raw=True)]],
    [[column(exponent=-129)]], [[column(unit=256)]], [[column(exponent=False)]],
    [[[b"bad", 1, [0, 27]]]],
])
def test_malformed_or_historical_buffers_are_rejected(snapshot):
    with pytest.raises(GroupDecodeError):
        decode_group(snapshot, POWER)


def test_tariff_extra_fields_and_unused_placeholders():
    tariff = column("1.1.1.8.1.255", 123, 3, 30) + [9999, 0]
    unused = column("255.2.255.8.0.255", 0, 0, 255)
    rows = decode_group(buffer(tariff, unused), "255.255.98.133.1.255")
    assert len(rows) == 1
    assert rows[0]["description"] == "Active energy import tariff 1"


def test_duplicate_obis_is_never_silently_assigned_to_wrong_sensor():
    assert decode_group(buffer(column(), column(raw=999)), POWER) == []


def test_poll_reads_one_container_for_multiple_selected_sensors_and_handles_reordering():
    first, second = column(), column("1.1.2.7.0.255", 0)
    catalog, _ = discovered(snapshot=buffer(first, second))
    rows = reading_rows(catalog)
    fake = MagicMock()
    fake.read.return_value = buffer(second, first)
    client = MeterClient(MeterSettings.from_dict({"discovery_mode": "sl7000_grouped"}))
    run_locally(client, fake)
    values = client.poll(rows)
    fake.read.assert_called_once()
    assert values[rows[0]["key"]] == {"value": 12345, "error": None}
    assert values[rows[1]["key"]] == {"value": 0, "error": None}


def test_only_selected_containers_are_polled():
    catalog, _ = discovered()
    fake = MagicMock()
    fake.read.return_value = buffer()
    client = MeterClient(MeterSettings.from_dict({}))
    run_locally(client, fake)
    client.poll(reading_rows(catalog))
    assert fake.read.call_args.args[0].logicalName == POWER
    assert fake.read.call_count == 1
    assert client.poll([]) == {}
    assert fake.read.call_count == 1


@pytest.mark.parametrize("changed,error", [
    (buffer(column("1.1.2.7.0.255")), "measurement_missing_rediscover"),
    (buffer(column(unit=28)), "metadata_changed_rediscover"),
    (buffer(column(exponent=-2)), "metadata_changed_rediscover"),
    (buffer(column(raw=None)), "null_value"),
    (buffer(column(raw=float("nan"))), "non_finite_value"),
])
def test_poll_never_reuses_stale_or_incompatible_values(changed, error):
    catalog, _ = discovered()
    rows = reading_rows(catalog)
    client = MeterClient(MeterSettings.from_dict({}))
    fake = MagicMock()
    fake.read.return_value = changed
    run_locally(client, fake)
    assert client.poll(rows)[rows[0]["key"]] == {"value": None, "error": error}


def test_failed_container_is_isolated_from_other_selected_containers():
    power_catalog, _ = discovered()
    phase_catalog, _ = discovered(PHASE, buffer(column("1.1.32.7.0.255", 2300, -1, 35)))
    rows = reading_rows(power_catalog) + reading_rows(phase_catalog)
    fake = MagicMock()
    fake.read.side_effect = [GXDLMSException(ErrorCode.READ_WRITE_DENIED),
                            buffer(column("1.1.32.7.0.255", 2300, -1, 35))]
    client = MeterClient(MeterSettings.from_dict({}))
    run_locally(client, fake)
    result = client.poll(rows)
    assert result[rows[0]["key"]]["error"] == "access_error_3"
    assert result[rows[1]["key"]] == {"value": 230, "error": None}


def test_modes_are_explicit_and_old_entries_default_to_association():
    settings = MeterSettings.from_dict({})
    assert settings.discovery_mode == "association"
    client = MeterClient(settings)
    client._run = MagicMock()
    client.discover()
    assert client._run.call_args.args[0] == client._discover
    grouped = MeterClient(MeterSettings.from_dict({"discovery_mode": "sl7000_grouped"}))
    grouped._run = MagicMock()
    grouped.discover()
    assert grouped._run.call_args.args[0] == grouped._discover_grouped
    with pytest.raises(ValueError):
        MeterSettings.from_dict({"discovery_mode": "sl7000_grouped", "logical_name_referencing": False})


def test_grouped_sensor_units_statistics_and_power_factor():
    catalog, _ = discovered(ENERGY, buffer(column("1.1.1.8.0.255", 100, 3, 30)))
    assert sensor_metadata(reading_rows(catalog)[0]) == ("Wh", "energy", "total_increasing")
    catalog, _ = discovered(snapshot=buffer())
    assert sensor_metadata(reading_rows(catalog)[0]) == ("W", "power", "measurement")
    pf = "1.1.98.128.5.255"
    catalog, _ = discovered(pf, buffer(column("1.1.13.7.0.255", 9800, -4, 255)))
    row = reading_rows(catalog)[0]
    assert sensor_metadata(row) == (None, "power_factor", "measurement")
    assert scalar_value(9800, row) == pytest.approx(0.98)
