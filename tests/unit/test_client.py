from concurrent.futures import ThreadPoolExecutor
from contextlib import contextmanager
import socket
import threading
import time
from unittest.mock import MagicMock, patch

import pytest
from gurux_dlms import GXDLMSException
from gurux_dlms.enums import AccessMode, AccessMode3, ErrorCode, InterfaceType
from gurux_dlms.objects import GXDLMSAssociationLogicalName, GXDLMSRegister

from dlms_under_test.client import (
    MeterAuthenticationError, MeterClient, MeterError, Session, access_info, open_session, reading_rows,
)
from dlms_under_test.model import MeterSettings


def session(**values):
    return Session(MeterSettings.from_dict(values), time.monotonic() + 30)


def test_hdlc_address_and_snrm():
    meter = session()
    assert meter.client.serverAddress == (1 << 7 | 11)
    assert meter.client.interfaceType == InterfaceType.HDLC
    request = meter.client.snrmRequest()
    assert request[0] == request[-1] == 0x7e
    assert b"test-password" not in request
    assert session(server_address_size=4).client.serverAddress == (1 << 14 | 11)
    assert session(interface="WRAPPER").client.serverAddress == 1


def test_access_modes_and_v3_are_distinguished():
    obj = GXDLMSRegister("1.0.1.8.0.255")
    obj.setAccess(2, AccessMode.WRITE)
    assert access_info(obj, 2) == (2, False)
    obj.setAccess(2, AccessMode.AUTHENTICATED_READ)
    assert access_info(obj, 2)[1]
    obj.setAccess3(2, AccessMode3.WRITE)
    assert not access_info(obj, 2, True)[1]


class Chunks:
    def __init__(self, chunks):
        self.chunks = iter(chunks)

    def settimeout(self, timeout):
        pass

    def recv(self, count):
        return next(self.chunks, b"")


def wrapper(payload):
    return b"\x00\x01\x00\x01\x00\x07" + len(payload).to_bytes(2, "big") + payload


def test_tcp_fragmentation_and_coalesced_wrapper_frames():
    meter = session(interface="WRAPPER")
    first, second = wrapper(b"first"), wrapper(b"second")
    meter.sock = Chunks([first[:1], first[1:7], first[7:] + second])
    assert meter._receive_frame() == first
    assert meter._receive_frame() == second


def test_fragmented_hdlc_frame_and_idle_flags():
    meter = session()
    frame = meter.client.snrmRequest()
    meter.sock = Chunks([b"\x7e" + frame[:2], frame[2:4], frame[4:]])
    assert meter._receive_frame() == frame


@pytest.mark.parametrize("interface,data", [("HDLC", b"HTTP/1.1"), ("WRAPPER", b"bad data!")])
def test_wrong_gateway_mode_fails_cleanly(interface, data):
    meter = session(interface=interface)
    meter.sock = Chunks([data])
    with pytest.raises(MeterError):
        meter._receive_frame()


def test_closed_gateway_and_deadline():
    meter = session()
    meter.sock = Chunks([])
    with pytest.raises(ConnectionError):
        meter._receive_frame()
    meter.deadline = time.monotonic() - 1
    with pytest.raises(TimeoutError):
        meter.remaining()


def test_real_gurux_decodes_fragmented_numeric_response_over_tcp():
    """Actual localhost socket and Gurux parser; not a mocked protocol decoder."""
    listener = socket.socket()
    listener.bind(("127.0.0.1", 0))
    listener.listen()

    def serve():
        with listener:
            conn, _ = listener.accept()
            with conn:
                conn.recv(4096)
                # GET-response-normal, invoke-id 0xC1, success, uint32 12345.
                response = wrapper(bytes.fromhex("c401c1000600003039"))
                conn.sendall(response[:3])
                conn.sendall(response[3:])

    worker = threading.Thread(target=serve)
    worker.start()
    meter = session(interface="WRAPPER")
    meter.sock = socket.create_connection(listener.getsockname(), 2)
    try:
        reply = meter.exchange(b"read")
        assert reply.value == 12345
    finally:
        meter.sock.close()
        worker.join(timeout=2)


def test_block_transfer_continuations_are_requested():
    meter = session()
    meter.client = MagicMock()
    meter.client.receiverReady.return_value = b"next"
    seen = []

    def packet(request, reply):
        seen.append(request)
        reply.moreData = 1 if len(seen) == 1 else 0

    meter._packet = packet
    meter.exchange(b"start")
    assert seen == [b"start", b"next"]


def test_discovery_keeps_full_catalog_and_extracts_scaler():
    reg = GXDLMSRegister("1.0.1.8.0.255")
    reg.description = "Import energy"
    reg.setAccess(2, AccessMode.READ)
    association = GXDLMSAssociationLogicalName()
    mock = MagicMock()
    mock.client.parseObjects.return_value = [association, reg]
    mock.read.return_value = [-1, 30]
    catalog = MeterClient._discover(mock)
    assert len(catalog) == 2
    rows = reading_rows(catalog)
    assert len(rows) == 1
    assert rows[0]["scaler"] == 0.1
    assert rows[0]["key"] == "3:1.0.1.8.0.255:2"
    assert catalog[1]["attributes"][1]["readable"]


def test_v3_read_denied_is_not_selectable():
    association = GXDLMSAssociationLogicalName()
    association.version = 3
    reg = GXDLMSRegister("1.0.1.8.0.255")
    reg.setAccess3(2, AccessMode3.NO_ACCESS)
    mock = MagicMock()
    mock.client.parseObjects.return_value = [association, reg]
    assert not reading_rows(MeterClient._discover(mock))


def test_register_access_error_does_not_hide_successful_readings():
    client = MeterClient(MeterSettings.from_dict({}))
    fake = MagicMock()
    fake.read.side_effect = [GXDLMSException(ErrorCode.READ_WRITE_DENIED), 12345]
    rows = [{"key": key, "class_id": 3, "obis": f"1.0.{i}.8.0.255", "attribute": 2,
             "version": 0, "short_name": 0, "scaler": 0.1, "unit": 30}
            for i, key in enumerate(("a", "b"), 1)]
    client._run = lambda operation, budget: operation(fake)
    values = client.poll(rows)
    assert values["a"]["error"] == "access_error_3"
    assert values["b"]["value"] == 1234.5


def test_failed_connect_always_closes_session():
    with patch("dlms_under_test.client.Session") as factory:
        factory.return_value.connect.side_effect = MeterAuthenticationError()
        with pytest.raises(MeterAuthenticationError):
            with open_session(MeterSettings.from_dict({}), time.monotonic() + 10):
                pass
        factory.return_value.close.assert_called_once()


def test_transient_connection_failure_retries_with_new_session():
    client = MeterClient(MeterSettings.from_dict({"retries": 1}))
    with patch("dlms_under_test.client.open_session") as opened:
        opened.side_effect = [TimeoutError(), MagicMock()]
        assert client._run(lambda _: "ok", 10) == "ok"
        assert opened.call_count == 2


def test_same_meter_operations_are_serialized_across_worker_threads():
    client = MeterClient(MeterSettings.from_dict({}))
    running, peak = 0, 0

    @contextmanager
    def fake_session(*_):
        yield None

    def operation(_):
        nonlocal running, peak
        running += 1
        peak = max(peak, running)
        time.sleep(0.02)
        running -= 1

    with patch("dlms_under_test.client.open_session", fake_session):
        with ThreadPoolExecutor(max_workers=2) as executor:
            futures = [executor.submit(client._run, operation, 10) for _ in range(2)]
            for future in futures:
                future.result()
    assert peak == 1
