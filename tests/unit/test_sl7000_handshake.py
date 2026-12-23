"""Synthetic legacy peer checks the successful capture's public negotiation.

No credentials, serial numbers, measurement values or packet fixtures from the
private captures are stored here. Gurux validates frame CRCs and sequence state.
"""

import time
from unittest.mock import patch

import pytest
from gurux_dlms import GXByteBuffer, GXDLMSClient
from gurux_dlms.GXDLMS import GXDLMS
from gurux_dlms.GXDLMSSettings import GXDLMSSettings
from gurux_dlms.enums import InterfaceType, ObjectType, Priority

from dlms_under_test.client import MeterClient, MeterHandshakeError, Session
from dlms_under_test.model import MeterSettings
from dlms_under_test.sl7000 import decode_group


SNRM_PARAMETERS = bytes.fromhex("818012050180060180070400000001080400000007")
USER_INFORMATION = bytes.fromhex("040e01000000065f1f04001c1e7d0000")
POWER = "1.1.98.128.3.255"


def parameters(**values):
    return MeterSettings.from_dict({"discovery_mode": "sl7000_grouped", "client_address": 3,
                                    "physical_server": 17, "server_address_size": 4,
                                    "password": "testpass", **values})


def information(frame):
    position = 3
    for _ in range(2):
        while not frame[position] & 1:
            position += 1
        position += 1
    control = frame[position]
    position += 1
    return control, bytes(frame[position + 2:-3]) if len(frame) > position + 3 else b""


def public_user_information(aarq):
    # Test AARQs are short-form BER; only return the public initiate parameters.
    assert aarq[0] == 0x60 and aarq[1] < 128
    position = 2
    while position < len(aarq):
        tag, length = aarq[position:position + 2]
        position += 2
        value = aarq[position:position + length]
        position += length
        if tag == 0xBE:
            return bytes(value)
    raise AssertionError("Missing user-information")


class LegacyPeer:
    """Respond only to the compatible association and stream a seven-frame window."""

    def __init__(self, respond_to_snrm=True):
        self.settings = GXDLMSSettings(True, None)
        self.settings.interfaceType = InterfaceType.HDLC
        self.settings.clientAddress, self.settings.serverAddress = 3, 16401
        self.settings.serverAddressSize = 4
        self.settings.hdlc.maxInfoTX = 128
        self.pending = bytearray()
        self.waiting = []
        self.server_ns = 0
        self.rr_count = 0
        self.read_count = 0
        self.respond_to_snrm = respond_to_snrm
        self.snrm = None

    def settimeout(self, _):
        pass

    def close(self):
        pass

    def recv(self, _):
        if not self.pending:
            raise TimeoutError("Synthetic peer awaits compatible negotiation or RR")
        result = self.pending[:11]
        del self.pending[:11]
        return result

    def _enqueue_application(self, pdu, request_control):
        data = GXByteBuffer(b"\xe6\xe7\x00" + pdu)
        nr = (((request_control >> 1) & 7) + 1) & 7
        frames = []
        while data.available():
            # Gurux includes LLC in its first 128-byte information frame.
            final = data.available() <= (125 if data.position == 0 else 128)
            poll = final or (len(frames) + 1) % 7 == 0
            control = (nr << 5) | (self.server_ns << 1) | (0x10 if poll else 0)
            assert control != 0  # Zero is Gurux's auto-sequence sentinel.
            frames.append(GXDLMS.getHdlcFrame(self.settings, control, data))
            self.server_ns = (self.server_ns + 1) % 8
        self.pending.extend(b"".join(frames[:7]))
        self.waiting = frames[7:]

    def sendall(self, request):
        control, info = information(request)
        if control == 0x93:
            self.snrm = info
            if self.respond_to_snrm:
                # Server TX window 7 / RX window 1, inverse of the client.
                ua = GXByteBuffer(bytes.fromhex("818012050180060180070400000007080400000001"))
                self.pending.extend(GXDLMS.getHdlcFrame(self.settings, 0x73, ua))
            return
        if control == 0x53:
            return
        if control & 3 == 1:
            self.rr_count += 1
            self.pending.extend(b"".join(self.waiting[:7]))
            self.waiting = self.waiting[7:]
            return
        assert info[:3] == b"\xe6\xe6\x00"
        pdu = info[3:]
        if pdu[0] == 0x60:
            if public_user_information(pdu) != USER_INFORMATION:
                return  # Reproduce the observed missing AARE for the old proposal.
            # Plain, successful AARE with a server-selected max PDU of 8500.
            aare = bytes.fromhex("6129a109060760857405080101a203020100a305a103020100"
                                 "be10040e0800065f1f040000301d21340007")
            self._enqueue_application(aare, control)
        elif pdu[0] == 0xC0:
            self.read_count += 1
            assert pdu[2] == 0x41  # Normal priority, confirmed service, invoke ID 1.
            assert int.from_bytes(pdu[3:5], "big") == 7
            assert pdu[5:11] == bytes([1, 1, 98, 128, 3, 255])
            # 52 synthetic columns produce a nine-frame grouped response.
            value = bytearray(bytes.fromhex("01010234"))
            for index in range(1, 53):
                value.extend(b"\x02\x03\x09\x06" + bytes([1, 1, index, 7, 0, 255]))
                value.extend(b"\x06" + (index * 100).to_bytes(4, "big"))
                value.extend(bytes.fromhex("02020fff161b"))
            self._enqueue_application(bytes([0xC4, 1, pdu[2], 0]) + value, control)
        else:
            raise AssertionError("Unexpected operation in read-only session")


def test_grouped_negotiation_matches_successful_capture_public_fields():
    session = Session(parameters(), time.monotonic() + 10)
    assert information(session._snrm_request())[1] == SNRM_PARAMETERS
    aarq = information(session.client.aarqRequest()[0])[1][3:]
    assert public_user_information(aarq) == USER_INFORMATION
    assert session.client.priority == Priority.NORMAL
    assert session.client.hdlcSettings.windowSizeTX == 1
    assert session.client.hdlcSettings.windowSizeRX == 7


def test_full_legacy_handshake_negotiated_pdu_and_windowed_group_response():
    peer = LegacyPeer()
    session = Session(parameters(), time.monotonic() + 10)
    with patch("dlms_under_test.client.socket.create_connection", return_value=peer):
        session.connect()
        assert session.client.maxReceivePDUSize == 8500  # No zero-sized PDU after AARE.
        assert peer.snrm == SNRM_PARAMETERS
        obj = GXDLMSClient.createObject(ObjectType.PROFILE_GENERIC)
        obj.logicalName = POWER
        rows = decode_group(session.read(obj, 2), POWER)
        assert len(rows) == 52
        assert rows[0]["raw"] == 100
        assert rows[-1]["raw"] == 5200
        assert peer.rr_count == 1  # Seven frames received before requesting the last two.
        assert peer.read_count == 1
        session.close()


def test_association_view_keeps_original_gurux_negotiation():
    session = Session(parameters(discovery_mode="association"), time.monotonic() + 10)
    assert information(session._snrm_request())[1] == b""
    assert session.client.maxReceivePDUSize == 65535
    assert session.client.priority == Priority.HIGH
    assert session.client.hdlcSettings.windowSizeRX == 1


def test_grouped_wrapper_does_not_use_hdlc_legacy_profile():
    session = Session(parameters(interface="WRAPPER"), time.monotonic() + 10)
    assert session._snrm_request() is None
    assert session.client.maxReceivePDUSize == 65535


@pytest.mark.parametrize("respond,mode,phase", [
    (False, "sl7000_grouped", "hdlc"),
    (True, "association", "association"),
])
def test_handshake_failures_report_the_phase_without_credentials(respond, mode, phase):
    session = Session(parameters(discovery_mode=mode), time.monotonic() + 10)
    with patch("dlms_under_test.client.socket.create_connection", return_value=LegacyPeer(respond)):
        with pytest.raises(MeterHandshakeError) as caught:
            session.connect()
        assert caught.value.phase == phase
        assert "testpass" not in str(caught.value)
        session.close()


def test_handshake_failure_is_retried_and_preserves_final_phase():
    client = MeterClient(parameters(retries=1))
    with patch("dlms_under_test.client.open_session", side_effect=MeterHandshakeError("association")) as opened:
        with pytest.raises(MeterHandshakeError) as caught:
            client._run(lambda _: None, 10)
        assert caught.value.phase == "association"
        assert opened.call_count == 2


@pytest.mark.parametrize("corruption", ["crc", "sequence"])
def test_legacy_window_fix_still_rejects_bad_crc_or_sequence(corruption):
    class InvalidPeer(LegacyPeer):
        def sendall(self, request):
            super().sendall(request)
            control, info = information(request)
            if not control & 1 and info[3:4] == b"\xc0" and self.waiting:
                final = bytearray(self.waiting[-1])
                if corruption == "crc":
                    final[-2] ^= 1
                else:
                    final_control, final_info = information(final)
                    # A different N(S), with a valid recomputed frame CRC.
                    bad_control = (final_control & 0xF0) | ((final_control + 2) & 0x0E)
                    final = GXDLMS.getHdlcFrame(self.settings, bad_control, GXByteBuffer(final_info))
                self.waiting[-1] = final

    session = Session(parameters(), time.monotonic() + 10)
    with patch("dlms_under_test.client.socket.create_connection", return_value=InvalidPeer()):
        session.connect()
        obj = GXDLMSClient.createObject(ObjectType.PROFILE_GENERIC)
        obj.logicalName = POWER
        if corruption == "crc":
            with pytest.raises(Exception, match="Wrong CRC"):
                session.read(obj, 2)
        else:
            with pytest.raises(TimeoutError):
                session.read(obj, 2)
        session.close()
