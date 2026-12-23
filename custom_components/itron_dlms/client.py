"""Read-only DLMS/COSEM over TCP using Gurux protocol encoding and decoding.

No raw frames or passwords are logged. Sessions are opened per scan/poll and
closed in finally blocks. A thread lock also protects calls after cancellation
of their awaiting HA task: executor work may still be running at that point.
"""

from contextlib import contextmanager
import socket
import threading
import time

from gurux_dlms import GXByteBuffer, GXDLMSClient, GXDLMSException, GXReplyData
from gurux_dlms.GXDLMS import GXDLMS
from gurux_dlms.enums import Authentication, Command, Conformance, InterfaceType, ObjectType, Priority

from .model import MeterSettings, scalar_value
from .sl7000 import GROUPS, GroupDecodeError, decode_group

# A gateway may expose several physical meters while allowing only one session.
# Share the lock across config flows, reconfiguration and all runtime clients.
_ENDPOINT_LOCKS = {}


class MeterError(Exception):
    """A connection, protocol or meter error."""


class MeterAuthenticationError(MeterError):
    """The meter rejected association/authentication."""


class MeterHandshakeError(MeterError):
    """A failed transport exchange during a known handshake phase."""

    def __init__(self, phase):
        super().__init__(f"Meter did not complete {phase} negotiation")
        self.phase = phase


class Session:
    """A single blocking session, used only in executor workers."""

    def __init__(self, settings: MeterSettings, deadline: float):
        self.settings = settings
        self.deadline = deadline
        self.sock = None
        self.pending = bytearray()
        server = (GXDLMSClient.getServerAddress(settings.logical_server, settings.physical_server,
                                               settings.server_address_size)
                  if settings.interface == "HDLC" else settings.logical_server)
        password = (bytes.fromhex(settings.password) if settings.password_hex
                    else settings.password.encode("ascii"))
        self.client = GXDLMSClient(
            settings.logical_name_referencing, settings.client_address, server,
            Authentication[settings.authentication], bytearray(password), InterfaceType[settings.interface],
        )
        self.client.serverAddressSize = settings.server_address_size
        self.client.hdlcSettings.maxInfoTX = settings.hdlc_max_info
        self.client.hdlcSettings.maxInfoRX = settings.hdlc_max_info
        self.client.hdlcSettings.windowSizeTX = settings.hdlc_window
        self.client.hdlcSettings.windowSizeRX = settings.hdlc_window
        self.legacy_hdlc = settings.discovery_mode == "sl7000_grouped" and settings.interface == "HDLC"
        if self.legacy_hdlc:
            # AceVision's successful legacy SL7000 association proposes the wire
            # bit string 1C 1E 7D. Gurux represents conformance in reversed bit order.
            self.client.proposedConformance = Conformance(0xBE7838)
            # This legacy profile advertises 0000, then uses the server's AARE PDU
            # limit. Do not apply this interoperability setting to standard mode.
            self.client.maxReceivePDUSize = 0
            self.client.priority = Priority.NORMAL
            self.client.hdlcSettings.windowSizeRX = 7

    def _snrm_request(self):
        request = self.client.snrmRequest()  # Initialize Gurux's link/session state.
        if not self.legacy_hdlc:
            return request
        # Gurux omits default-valued parameters. Older SL7000 firmware expects the
        # full parameter group, including explicit 128-byte lengths and TX window 1.
        hdlc = self.client.hdlcSettings
        parameters = bytearray(b"\x81\x80\x00")
        for tag, value in ((5, hdlc.maxInfoTX), (6, hdlc.maxInfoRX)):
            width = max(1, (value.bit_length() + 7) // 8)
            parameters.extend((tag, width))
            parameters.extend(value.to_bytes(width, "big"))
        for tag, value in ((7, hdlc.windowSizeTX), (8, hdlc.windowSizeRX)):
            parameters.extend((tag, 4))
            parameters.extend(value.to_bytes(4, "big"))
        parameters[2] = len(parameters) - 3
        return GXDLMS.getHdlcFrame(self.client.settings, Command.SNRM, GXByteBuffer(parameters))

    def remaining(self):
        remaining = self.deadline - time.monotonic()
        if remaining <= 0:
            raise TimeoutError("Meter operation deadline exceeded")
        return min(self.settings.timeout, remaining)

    def connect(self):
        self.sock = socket.create_connection((self.settings.host.strip(), self.settings.port), self.remaining())
        request = self._snrm_request()
        if request:
            try:
                reply = self.exchange(request)
            except OSError as err:
                raise MeterHandshakeError("hdlc") from err
            self.client.parseUAResponse(reply.data)
        try:
            reply = self.exchange(self.client.aarqRequest())
        except OSError as err:
            raise MeterHandshakeError("association") from err
        try:
            self.client.parseAareResponse(reply.data)
        except GXDLMSException as err:
            raise MeterAuthenticationError("Association rejected; check authentication and addressing") from err

    def close(self):
        if self.sock:
            try:
                # Best effort disconnect; never spend another reply timeout on cleanup.
                self.sock.settimeout(0.2)
                request = self.client.disconnectRequest()
                if request:
                    self.sock.sendall(request)
            except Exception:
                pass
            finally:
                self.sock.close()
                self.sock = None

    def _receive_frame(self):
        while True:
            if self.settings.interface == "WRAPPER":
                if len(self.pending) >= 8:
                    if self.pending[:2] != b"\x00\x01":
                        raise MeterError("Invalid DLMS wrapper header")
                    size = 8 + int.from_bytes(self.pending[6:8], "big")
                    if len(self.pending) >= size:
                        frame = self.pending[:size]
                        del self.pending[:size]
                        return frame
            else:
                if self.pending and self.pending[0] != 0x7E:
                    raise MeterError("Expected an HDLC frame; check gateway transport mode")
                # Adjacent flags are legal idle flags.
                while len(self.pending) > 1 and self.pending[:2] == b"\x7e\x7e":
                    del self.pending[0]
                if len(self.pending) >= 3:
                    if self.pending[1] & 0xF0 != 0xA0:
                        raise MeterError("Invalid HDLC frame format")
                    size = 2 + ((self.pending[1] & 7) << 8 | self.pending[2])
                    if size < 9:
                        raise MeterError("Invalid HDLC frame length")
                    if len(self.pending) >= size:
                        frame = self.pending[:size]
                        if frame[-1] != 0x7E:
                            raise MeterError("Invalid HDLC closing flag")
                        del self.pending[:size]
                        return frame
            self.sock.settimeout(self.remaining())
            chunk = self.sock.recv(4096)
            if not chunk:
                raise ConnectionError("Gateway closed the connection")
            self.pending.extend(chunk)
            if len(self.pending) > 131072:
                raise MeterError("Response buffer limit exceeded")

    def _packet(self, request, reply):
        self.sock.settimeout(self.remaining())
        if request:
            self.sock.sendall(request)
        notify = GXReplyData()
        for _ in range(8192):
            frame = self._receive_frame()
            incoming = GXByteBuffer(frame)
            previous = self._legacy_final_transition(frame)
            try:
                complete = self.client.getData(incoming, reply, notify)
            finally:
                # If Gurux did not accept a new sequence (e.g. address/CRC failure),
                # restore the previous bookkeeping. Never alter incoming bytes.
                if previous is not None and self.client.settings.receiverFrame == (previous | 0x10):
                    self.client.settings.receiverFrame = previous
            if complete:
                if reply.error:
                    raise GXDLMSException(reply.error)
                return
        raise MeterError("Too many unsolicited frames")

    def _legacy_final_transition(self, frame):
        """Handle a legal final-bit transition after RR in a multi-frame window.

        Gurux 1.0.204 compares the previous P/F bit as part of the next sequence
        after RR. The legacy meter can set F on the next I-frame after an F=0
        I-frame. Normalize only that remembered bit, only for the exact expected
        N(S) and unchanged N(R); Gurux still checks addresses, sequence and CRCs.
        """
        if not self.legacy_hdlc:
            return None
        state = self.client.settings
        previous = state.receiverFrame
        if state.hdlc.windowSizeRX <= 1 or not state.senderFrame & 1 or previous & 0x10:
            return None
        position = 3
        for _ in range(2):
            for _ in range(4):
                if position >= len(frame) - 3:
                    return None
                octet = frame[position]
                position += 1
                if octet & 1:
                    break
            else:
                return None
        if position >= len(frame) - 3:
            return None
        expected = (previous & 0xE0) | ((previous + 2) & 0x0E) | 0x10
        if frame[position] != expected:
            return None
        state.receiverFrame = previous | 0x10
        return previous

    def exchange(self, requests):
        reply = GXReplyData()
        if not requests:
            return reply
        frames = requests if isinstance(requests, list) else [requests]
        for request in frames:
            reply.clear()
            self._packet(request, reply)
            blocks = 0
            while reply.isMoreData():
                blocks += 1
                if blocks > 8192 or reply.data.size > 8 * 1024 * 1024:
                    raise MeterError("DLMS block transfer limit exceeded")
                request = None if reply.isStreaming() else self.client.receiverReady(reply)
                self._packet(request, reply)
        return reply

    def read(self, obj, attribute):
        return self.exchange(self.client.read(obj, attribute)).value


@contextmanager
def open_session(settings, deadline):
    session = Session(settings, deadline)
    try:
        session.connect()
        yield session
    finally:
        session.close()


def access_info(obj, attribute, access_v3=False):
    if access_v3:
        access = int(obj.getAccess3(attribute))
        return access, bool(access & 1)
    access = int(obj.getAccess(attribute))
    return access, access in (1, 3, 4, 6)


class MeterClient:
    def __init__(self, settings):
        self.settings = settings
        endpoint = (settings.host.strip().lower(), settings.port)
        self._lock = _ENDPOINT_LOCKS.setdefault(endpoint, threading.Lock())

    def _run(self, operation, budget):
        with self._lock:
            deadline = time.monotonic() + budget
            for attempt in range(self.settings.retries + 1):
                try:
                    with open_session(self.settings, deadline) as session:
                        return operation(session)
                except (OSError, MeterHandshakeError) as err:
                    if attempt == self.settings.retries or time.monotonic() >= deadline:
                        if isinstance(err, MeterHandshakeError):
                            raise
                        raise MeterError("Meter connection timed out or failed") from err
                except MeterError:
                    raise
                except Exception as err:
                    # Do not include library exception strings: some contain wire data.
                    raise MeterError("DLMS request failed; check device settings and access rights") from err

    def discover(self):
        operation = self._discover_grouped if self.settings.discovery_mode == "sl7000_grouped" else self._discover
        return self._run(operation, 600)

    @staticmethod
    def _discover_grouped(session):
        catalog = []
        for container, description in GROUPS.items():
            obj = GXDLMSClient.createObject(ObjectType.PROFILE_GENERIC)
            obj.logicalName = container
            base = {"obis": container, "class_id": 7, "version": 0, "short_name": 0,
                    "description": description, "type": "SL7000_GROUP", "readings": [],
                    "attributes": [{"index": 2, "name": "Buffer", "access": None,
                                    "readable": False}], "discovery_error": None}
            try:
                readings = decode_group(session.read(obj, 2), container)
                # Cache definitions, never the meter's instantaneous values.
                base["readings"] = [{k: v for k, v in row.items() if k != "raw"} for row in readings]
                base["attributes"][0]["readable"] = True
            except GXDLMSException as err:
                base["discovery_error"] = f"access_error_{err.errorCode}"
            except GroupDecodeError as err:
                base["discovery_error"] = str(err)
            catalog.append(base)
        if not any(group["readings"] for group in catalog):
            raise MeterError("No supported SL7000 measurement groups could be read")
        return catalog

    @staticmethod
    def _discover(session):
        reply = session.exchange(session.client.getObjectsRequest())
        objects = session.client.parseObjects(reply.data, False, False)
        access_v3 = any(obj.objectType == ObjectType.ASSOCIATION_LOGICAL_NAME and obj.version >= 3
                        for obj in objects)
        catalog = []
        for obj in objects:
            class_id = int(obj.objectType)
            base = {"obis": obj.logicalName, "class_id": class_id, "version": obj.version,
                    "short_name": obj.shortName, "description": obj.description or "",
                    "type": getattr(obj.objectType, "name", str(class_id))}
            try:
                names = obj.getNames()
                count = obj.getAttributeCount()
            except (AttributeError, NotImplementedError, ValueError):
                names, count = (), 0
            base["attributes"] = [
                {"index": i, "name": str(names[i - 1]) if len(names) >= i else str(i),
                 "access": access_info(obj, i, access_v3)[0],
                 "readable": access_info(obj, i, access_v3)[1]}
                for i in range(1, count + 1)
            ]
            base["readings"] = []
            # Scalar data/register values only; no profile buffers or method calls.
            indexes = {1: (2,), 3: (2,), 4: (2,), 5: (2, 3)}.get(class_id, ())
            readable = [i for i in indexes if access_info(obj, i, access_v3)[1]]
            scaler, unit, metadata_error = None, None, None
            if readable and class_id in (3, 4, 5):
                try:
                    attribute = 4 if class_id == 5 else 3
                    value = session.read(obj, attribute)
                    if not isinstance(value, (list, tuple)) or len(value) != 2:
                        raise ValueError("Invalid scaler/unit structure")
                    scaler = 10 ** int(value[0])
                    unit = int(value[1])
                except GXDLMSException:
                    metadata_error = "scaler_access_denied"
            for attribute in readable:
                base["readings"].append({
                    "key": f"{class_id}:{obj.logicalName}:{attribute}",
                    "attribute": attribute, "scaler": scaler, "unit": unit,
                    "metadata_error": metadata_error,
                    "attribute_name": (("Last average" if attribute == 3 else "Current average")
                                       if class_id == 5 else "Value"),
                })
            catalog.append(base)
        return catalog

    def poll(self, rows):
        if not rows:
            return {}

        def read_selected(session):
            values = {}
            grouped = {}
            for row in rows:
                if row.get("source") == "sl7000_grouped":
                    grouped.setdefault(row["container_obis"], []).append(row)
                    continue
                obj = GXDLMSClient.createObject(ObjectType(row["class_id"]))
                obj.logicalName, obj.shortName, obj.version = row["obis"], row["short_name"], row["version"]
                try:
                    value = scalar_value(session.read(obj, row["attribute"]), row)
                    values[row["key"]] = {"value": value, "error": None}
                except GXDLMSException as err:
                    values[row["key"]] = {"value": None, "error": f"access_error_{err.errorCode}"}
                except ValueError as err:
                    values[row["key"]] = {"value": None, "error": str(err)}
            for container, selected in grouped.items():
                obj = GXDLMSClient.createObject(ObjectType.PROFILE_GENERIC)
                obj.logicalName = container
                try:
                    decoded = {item["key"]: item for item in decode_group(session.read(obj, 2), container)}
                except (GXDLMSException, GroupDecodeError) as err:
                    error = (f"access_error_{err.errorCode}" if isinstance(err, GXDLMSException) else str(err))
                    for row in selected:
                        values[row["key"]] = {"value": None, "error": error}
                    continue
                for row in selected:
                    current = decoded.get(row["key"])
                    error, value = None, None
                    if current is None:
                        error = "measurement_missing_rediscover"
                    elif current["unit"] != row.get("unit") or current["scaler"] != row.get("scaler"):
                        error = "metadata_changed_rediscover"
                    else:
                        try:
                            value = scalar_value(current["raw"], row)
                        except ValueError as err:
                            error = str(err)
                    values[row["key"]] = {"value": value, "error": error}
            return values

        return self._run(read_selected, 120)


def reading_rows(catalog):
    return [{**{k: v for k, v in obj.items() if k not in ("attributes", "readings")}, **reading}
            for obj in catalog for reading in obj["readings"]]
