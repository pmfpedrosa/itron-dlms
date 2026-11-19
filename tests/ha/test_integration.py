"""Exercise real HA flow/entity/coordinator classes with a fake meter boundary."""

import asyncio
from types import SimpleNamespace
from unittest.mock import AsyncMock, MagicMock, patch

import pytest
import pytest_asyncio

from homeassistant.config_entries import ConfigEntryState
from homeassistant.data_entry_flow import FlowResultType
from homeassistant.exceptions import ConfigEntryAuthFailed
from homeassistant.helpers.update_coordinator import UpdateFailed

from custom_components.itron_dlms import async_setup_entry, async_unload_entry
from custom_components.itron_dlms.client import MeterAuthenticationError, MeterError
from custom_components.itron_dlms.config_flow import ItronConfigFlow, ItronOptionsFlow
from custom_components.itron_dlms.const import DEFAULTS
from custom_components.itron_dlms.coordinator import MeterCoordinator
from custom_components.itron_dlms.diagnostics import async_get_config_entry_diagnostics
from custom_components.itron_dlms.model import MeterSettings
from custom_components.itron_dlms.sensor import MeterSensor


CATALOG = [{"obis": "1.0.1.8.0.255", "class_id": 3, "version": 0, "short_name": 0,
            "type": "REGISTER", "description": "Import energy", "attributes": [],
            "readings": [{"key": "3:1.0.1.8.0.255:2", "attribute": 2,
                          "attribute_name": "Value", "scaler": 0.1, "unit": 30}]}]
KEY = "3:1.0.1.8.0.255:2"


@pytest_asyncio.fixture
async def hass():
    instance = MagicMock()
    instance.config_entries.async_entries.return_value = []
    instance.async_add_executor_job = AsyncMock(side_effect=lambda method, *args: method(*args))
    instance.async_create_task = asyncio.create_task
    instance.config_entries.async_forward_entry_setups = AsyncMock()
    instance.config_entries.async_unload_platforms = AsyncMock(return_value=True)
    instance.config_entries.async_reload = AsyncMock()
    instance.loop = asyncio.get_running_loop()
    instance.is_stopping = False
    return instance


def entry(entry_id="meter-one", **values):
    result = MagicMock()
    result.entry_id = entry_id
    result.data = {**DEFAULTS, **values}
    result.options = {"catalog": CATALOG, "selected": [KEY]}
    result.state = ConfigEntryState.SETUP_IN_PROGRESS
    result.runtime_data = None
    return result


def flow(hass):
    result = ItronConfigFlow()
    result.hass = hass
    result.flow_id = "test-flow"
    result.handler = "itron_dlms"
    result.context = {"source": "user"}
    return result


async def discover(flow, settings=DEFAULTS):
    with patch("custom_components.itron_dlms.config_flow.MeterClient.discover", return_value=CATALOG):
        result = await flow.async_step_connection(dict(settings))
        assert result["type"] == FlowResultType.SHOW_PROGRESS
        await flow._scan_task
        result = await flow.async_step_discover()
        assert result["type"] == FlowResultType.SHOW_PROGRESS_DONE
        assert result["step_id"] == "registers"


async def test_first_meter_setup_and_selection(hass):
    setup = flow(hass)
    form = await setup.async_step_user()
    defaults = form["data_schema"]({})
    assert defaults["host"] == "192.0.2.1"
    assert defaults["client_address"] == 7
    await discover(setup)
    result = await setup.async_step_registers({"selected": [KEY]})
    assert result["type"] == FlowResultType.CREATE_ENTRY
    assert result["data"]["port"] == 703
    assert result["options"]["selected"] == [KEY]


async def test_duplicate_blocked_but_second_meter_allowed(hass):
    hass.config_entries.async_entries.return_value = [entry()]
    first = flow(hass)
    result = await first.async_step_connection(dict(DEFAULTS))
    assert result["errors"]["base"] == "already_configured"
    await discover(flow(hass), {**DEFAULTS, "host": "192.0.2.2"})


async def test_failed_auth_returns_to_connection_form(hass):
    setup = flow(hass)
    with patch("custom_components.itron_dlms.config_flow.MeterClient.discover",
               side_effect=MeterAuthenticationError()):
        await setup.async_step_connection(dict(DEFAULTS))
        await setup._scan_task
        assert (await setup.async_step_discover())["step_id"] == "connection"
    result = await setup.async_step_connection()
    assert result["errors"]["base"] == "invalid_auth"


async def test_invalid_selection_never_creates_entity(hass):
    setup = flow(hass)
    await discover(setup)
    result = await setup.async_step_registers({"selected": ["not-an-object"]})
    assert result["errors"]["base"] == "invalid_selection"


async def test_empty_selection_is_supported(hass):
    setup = flow(hass)
    await discover(setup)
    result = await setup.async_step_registers({"selected": []})
    assert result["options"]["selected"] == []


async def test_options_uses_cache_then_saves_new_selection(hass):
    current = entry()
    options = ItronOptionsFlow()
    options.hass, options.handler, options.flow_id = hass, current.entry_id, "options-flow"
    hass.config_entries.async_get_known_entry.return_value = current
    result = await options.async_step_init()
    assert result["type"] == FlowResultType.MENU
    with patch("custom_components.itron_dlms.config_flow.prune_entities") as prune:
        result = await options.async_step_registers({"selected": []})
        assert result["data"]["selected"] == []
        prune.assert_called_once_with(hass, current, [])


async def test_reconfigure_updates_existing_entry(hass):
    current = entry()
    setup = flow(hass)
    setup.context = {"source": "reconfigure", "entry_id": current.entry_id}
    hass.config_entries.async_get_known_entry.return_value = current
    hass.config_entries.async_get_entry.return_value = current
    hass.config_entries.async_entries.return_value = [current]
    with patch("custom_components.itron_dlms.config_flow.MeterClient.discover", return_value=CATALOG):
        await setup.async_step_reconfigure({**DEFAULTS, "poll_interval": 120})
        await setup._scan_task
        await setup.async_step_discover()
    with patch("custom_components.itron_dlms.config_flow.prune_entities"), \
         patch.object(setup, "async_update_reload_and_abort", return_value={"updated": True}) as update:
        assert await setup.async_step_registers({"selected": [KEY]}) == {"updated": True}
        assert update.call_args.kwargs["data"]["poll_interval"] == 120


async def test_coordinator_and_sensor_value_and_failure(hass):
    current = entry()
    client = SimpleNamespace(settings=MeterSettings.from_dict(current.data),
                             poll=MagicMock(return_value={KEY: {"value": 1234.5, "error": None}}))
    coordinator = MeterCoordinator(hass, current, client)
    assert coordinator.config_entry is current
    assert coordinator.update_interval.total_seconds() == 60
    coordinator.data = await coordinator._async_update_data()
    sensor = MeterSensor(coordinator, coordinator.rows[0])
    assert sensor.native_value == 1234.5
    assert sensor.native_unit_of_measurement == "Wh"
    assert sensor.state_class == "total_increasing"
    assert sensor.available
    coordinator.data[KEY] = {"value": None, "error": "access_error_3"}
    assert not sensor.available
    client.poll.side_effect = MeterError()
    with pytest.raises(UpdateFailed):
        await coordinator._async_update_data()
    client.poll.side_effect = MeterAuthenticationError()
    with pytest.raises(ConfigEntryAuthFailed):
        await coordinator._async_update_data()


async def test_setup_and_unload_forward_platforms(hass):
    current = entry()
    with patch("custom_components.itron_dlms.MeterClient") as factory:
        factory.return_value.settings = MeterSettings.from_dict(current.data)
        factory.return_value.poll.return_value = {KEY: {"value": 100, "error": None}}
        assert await async_setup_entry(hass, current)
    assert current.runtime_data.data[KEY]["value"] == 100
    hass.config_entries.async_forward_entry_setups.assert_awaited_once_with(current, ["sensor", "button"])
    assert await async_unload_entry(hass, current)


async def test_diagnostics_redacts_password_and_host(hass):
    current = entry(password="private-test-password")
    result = await async_get_config_entry_diagnostics(hass, current)
    assert result["settings"]["password"] == "**REDACTED**"
    assert result["settings"]["host"] == "**REDACTED**"
    assert result["association_view"] == CATALOG
