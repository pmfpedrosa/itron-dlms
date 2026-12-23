"""Serializable connection settings and discovered readings; no HA dependency."""

from dataclasses import asdict, dataclass
import math

from .const import DEFAULTS


@dataclass(frozen=True)
class MeterSettings:
    name: str
    host: str
    port: int
    interface: str
    logical_name_referencing: bool
    authentication: str
    password: str
    password_hex: bool
    client_address: int
    logical_server: int
    physical_server: int
    server_address_size: int
    timeout: float
    retries: int
    poll_interval: int
    hdlc_max_info: int
    hdlc_window: int
    discovery_mode: str = "association"

    @classmethod
    def from_dict(cls, values):
        merged = {**DEFAULTS, **{k: v for k, v in values.items() if k in DEFAULTS}}
        settings = cls(**merged)
        settings.validate()
        return settings

    def validate(self):
        if not self.host.strip() or not self.name.strip():
            raise ValueError("Name and host are required")
        if self.interface not in ("HDLC", "WRAPPER") or self.authentication not in ("NONE", "LOW"):
            raise ValueError("Unsupported interface or authentication")
        if self.discovery_mode not in ("association", "sl7000_grouped"):
            raise ValueError("Unsupported discovery mode")
        if self.discovery_mode == "sl7000_grouped" and not self.logical_name_referencing:
            raise ValueError("SL7000 grouped reads require logical name referencing")
        for value, minimum, maximum in (
            (self.port, 1, 65535), (self.client_address, 1, 127),
            (self.logical_server, 0, 16383), (self.physical_server, 0, 16383),
            (self.timeout, 1, 30), (self.retries, 0, 3), (self.poll_interval, 10, 86400),
            (self.hdlc_max_info, 32, 2030), (self.hdlc_window, 1, 7),
        ):
            if not minimum <= value <= maximum:
                raise ValueError("Connection setting outside supported range")
        if self.server_address_size not in (0, 2, 4):
            raise ValueError("Server address size must be auto, 2 or 4")
        if self.server_address_size == 2 and max(self.logical_server, self.physical_server) > 127:
            raise ValueError("Two-byte addressing requires server components below 128")
        if self.password_hex:
            bytes.fromhex(self.password)
        else:
            self.password.encode("ascii")

    @property
    def identity(self):
        # Password/client role do not change the identity of a physical endpoint.
        return (f"{self.host.strip().lower()}:{self.port}:"
                f"{self.logical_server}:{self.physical_server}")

    def to_dict(self):
        return asdict(self)


# DLMS unit -> HA unit, device class. No guess is made for unknown units.
UNITS = {
    9: ("°C", "temperature"), 27: ("W", "power"), 28: ("VA", "apparent_power"),
    29: ("var", "reactive_power"), 30: ("Wh", "energy"), 31: ("VAh", None),
    32: ("varh", "reactive_energy"), 33: ("A", "current"), 35: ("V", "voltage"),
    44: ("Hz", "frequency"), 56: ("%", None), 8: ("°", None),
}


def sensor_metadata(row):
    unit, device_class = UNITS.get(row.get("unit"), (None, None))
    # Only standard cumulative active-energy register OBIS patterns are eligible
    # for the Energy dashboard. Demand/interval/net registers must not be totals.
    parts = row["obis"].split(".")
    grouped = row.get("source") == "sl7000_grouped"
    if (grouped and len(parts) == 6 and parts[2] in ("13", "33", "53", "73")
            and parts[3] == "7" and row.get("unit") == 255):
        return None, "power_factor", "measurement"
    cumulative = (len(parts) == 6 and parts[0] == "1" and parts[2] in ("1", "2")
                  and parts[3] == "8" and (row["class_id"] in (3, 4) or grouped)
                  and row["attribute"] == 2 and device_class == "energy")
    state_class = "total_increasing" if cumulative else (
        "measurement" if unit and (row["class_id"] in (3, 4, 5) or grouped) else None
    )
    return unit, device_class, state_class


def scalar_value(value, row):
    """Convert raw replies once, without Gurux's automatic register scaling."""
    if value is None:
        raise ValueError("null_value")
    if sensor_metadata(row)[0] is not None and (isinstance(value, bool) or not isinstance(value, (int, float))):
        raise ValueError("unexpected_non_numeric_value")
    if isinstance(value, bool):
        return "on" if value else "off"
    if isinstance(value, (int, float)):
        scaler = row.get("scaler")
        if (row["class_id"] in (3, 4, 5) or row.get("source") == "sl7000_grouped") and scaler is None:
            raise ValueError("scaler_unavailable")
        number = value * scaler if scaler is not None else value
        if not math.isfinite(number):
            raise ValueError("non_finite_value")
        return number
    if isinstance(value, (bytes, bytearray)):
        # Preserve binary data faithfully, rather than guessing text encoding.
        return bytes(value).hex()[:255]
    if isinstance(value, str):
        if sensor_metadata(row)[0] is not None:
            raise ValueError("unexpected_text_value")
        return value[:255]
    raise ValueError("structured_value_not_supported")
