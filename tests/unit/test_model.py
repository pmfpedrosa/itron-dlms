import pytest

from dlms_under_test.model import MeterSettings, scalar_value, sensor_metadata


def row(**overrides):
    return {"class_id": 3, "obis": "1.0.1.8.0.255", "attribute": 2,
            "unit": 30, "scaler": 0.1, **overrides}


def test_defaults_and_identity():
    settings = MeterSettings.from_dict({})
    assert settings.host == "192.0.2.1"
    assert (settings.port, settings.client_address, settings.logical_server, settings.physical_server) == (703, 7, 1, 11)
    assert settings.identity == MeterSettings.from_dict({"password": "changed"}).identity
    assert settings.identity != MeterSettings.from_dict({"physical_server": 12}).identity
    assert settings.authentication == "LOW"


@pytest.mark.parametrize("values", [
    {"port": 0}, {"host": ""}, {"timeout": 0}, {"retries": 4},
    {"authentication": "HIGH"}, {"password_hex": True, "password": "gg"},
    {"server_address_size": 2, "physical_server": 128}, {"poll_interval": 1},
])
def test_invalid_settings(values):
    with pytest.raises(ValueError):
        MeterSettings.from_dict(values)


def test_scaling_is_applied_once_and_zero_is_valid():
    assert scalar_value(12345, row()) == 1234.5
    assert scalar_value(0, row()) == 0
    assert scalar_value(-45, row()) == -4.5


@pytest.mark.parametrize("value", [None, float("nan"), float("inf"), [1, 2], b"123", "123", True])
def test_invalid_sensor_values(value):
    with pytest.raises(ValueError):
        scalar_value(value, row())


def test_missing_scaler_never_silently_becomes_one():
    with pytest.raises(ValueError, match="scaler_unavailable"):
        scalar_value(1000, row(scaler=None))


def test_only_cumulative_active_energy_gets_total_increasing():
    assert sensor_metadata(row()) == ("Wh", "energy", "total_increasing")
    assert sensor_metadata(row(obis="1.0.2.8.0.255"))[2] == "total_increasing"
    assert sensor_metadata(row(class_id=5))[2] == "measurement"
    assert sensor_metadata(row(obis="1.0.1.7.0.255", unit=27)) == ("W", "power", "measurement")
    assert sensor_metadata(row(unit=255)) == (None, None, None)


def test_generic_data_is_scalar_only():
    data = row(class_id=1, unit=None, scaler=None)
    assert scalar_value(b"\xff\x00", data) == "ff00"
    assert scalar_value("serial number", data) == "serial number"
    assert scalar_value(True, data) == "on"
    with pytest.raises(ValueError):
        scalar_value([1, 2, 3], data)
