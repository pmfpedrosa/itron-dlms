"""SL7000 grouped buffers observed in AceVision's read-only DLMS exchange.

Each supported buffer is an array containing a single snapshot row. Its columns
are structures: [OBIS octets, raw numeric value, [scaler exponent, unit], ...].
Extra tariff fields are not exposed. No global OBIS scan or control method is used.
"""

from collections import Counter
import math


GROUPS = {
    "255.255.98.133.2.255": "Energy totals",
    "255.255.98.133.1.255": "Tariff energy",
    "1.1.98.128.3.255": "Power",
    "1.1.98.128.5.255": "Power factors",
    "1.1.98.128.4.255": "Phase currents and voltages",
    "1.1.98.128.2.255": "Neutral current and voltage",
    "1.1.98.128.1.255": "Phase angles",
}


class GroupDecodeError(ValueError):
    """The object does not contain a supported, unambiguous snapshot."""


def _integer(value):
    return isinstance(value, int) and not isinstance(value, bool)


def measurement_description(obis, group):
    """Provide names only for well-known electricity quantities in these buffers."""
    a, b, c, d, tariff, f = map(int, obis.split("."))
    if a != 1:
        return group
    if d == 7:
        names = {1: "Active power import", 2: "Active power export", 3: "Reactive power import",
                 4: "Reactive power export", 9: "Apparent power import", 10: "Apparent power export",
                 13: "Power factor", 21: "L1 active power import", 41: "L2 active power import",
                 61: "L3 active power import", 22: "L1 active power export", 42: "L2 active power export",
                 62: "L3 active power export", 31: "L1 current", 51: "L2 current", 71: "L3 current",
                 32: "L1 voltage", 52: "L2 voltage", 72: "L3 voltage", 33: "L1 power factor",
                 53: "L2 power factor", 73: "L3 power factor", 91: "Neutral current",
                 92: "Neutral voltage"}
        return names.get(c, group)
    if d == 8 and c in (1, 2):
        name = "Active energy import" if c == 1 else "Active energy export"
        return f"{name} tariff {tariff}" if tariff else name
    return group


def decode_group(buffer, container):
    """Return keyed raw readings; reject history tables instead of guessing a row.

    A source key includes container and OBIS, rather than a column position, so
    column reordering between polls does not silently swap sensor values.
    """
    if container not in GROUPS:
        raise GroupDecodeError("unknown_group")
    if not isinstance(buffer, (list, tuple)) or len(buffer) != 1:
        raise GroupDecodeError("expected_single_snapshot_row")
    columns = buffer[0]
    if not isinstance(columns, (list, tuple)) or not 1 <= len(columns) <= 2048:
        raise GroupDecodeError("invalid_snapshot_columns")
    result = []
    for column in columns:
        if not isinstance(column, (list, tuple)) or len(column) not in (3, 5):
            raise GroupDecodeError("invalid_measurement_structure")
        octets, raw, scaler_unit = column[:3]
        if not isinstance(octets, (bytes, bytearray)) or len(octets) != 6:
            raise GroupDecodeError("invalid_measurement_obis")
        # AceVision's energy buffer includes repeated unused-channel placeholders.
        if octets[0] == 255 and octets[2] == 255:
            continue
        if (not isinstance(scaler_unit, (list, tuple)) or len(scaler_unit) != 2
                or not all(_integer(v) for v in scaler_unit)):
            raise GroupDecodeError("invalid_scaler_unit")
        exponent, unit = map(int, scaler_unit)
        if not -128 <= exponent <= 127 or not 0 <= unit <= 255:
            raise GroupDecodeError("invalid_scaler_unit")
        if raw is not None and (isinstance(raw, bool) or not isinstance(raw, (int, float))):
            raise GroupDecodeError("non_numeric_measurement")
        obis = ".".join(map(str, octets))
        result.append({"key": f"sl7000:{container}:{obis}", "obis": obis, "raw": raw,
                       "container_obis": container, "source": "sl7000_grouped",
                       "scaler": math.pow(10, exponent), "unit": unit,
                       "description": measurement_description(obis, GROUPS[container]),
                       "attribute": 2, "attribute_name": GROUPS[container], "metadata_error": None})
    # Distinct readings sharing an OBIS have no reliable identity across reordered
    # columns. Exclude all ambiguous duplicates, rather than exposing the wrong one.
    counts = Counter(row["key"] for row in result)
    return [row for row in result if counts[row["key"]] == 1]
