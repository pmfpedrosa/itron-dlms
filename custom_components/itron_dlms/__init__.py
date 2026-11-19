"""Native multi-meter DLMS integration."""

from homeassistant.exceptions import ConfigEntryAuthFailed, ConfigEntryNotReady

from .client import MeterAuthenticationError, MeterClient, MeterError
from .const import PLATFORMS
from .coordinator import MeterCoordinator
from .model import MeterSettings


async def async_setup_entry(hass, entry):
    client = MeterClient(MeterSettings.from_dict(entry.data))
    coordinator = MeterCoordinator(hass, entry, client)
    # Allow installing with no selected readings. Discovery is cached at setup.
    try:
        await coordinator.async_config_entry_first_refresh()
    except MeterAuthenticationError as err:
        raise ConfigEntryAuthFailed("Meter authentication failed") from err
    except MeterError as err:
        raise ConfigEntryNotReady("Meter is unreachable") from err
    entry.runtime_data = coordinator
    entry.async_on_unload(entry.add_update_listener(_async_reload))
    await hass.config_entries.async_forward_entry_setups(entry, PLATFORMS)
    return True


async def _async_reload(hass, entry):
    await hass.config_entries.async_reload(entry.entry_id)


async def async_unload_entry(hass, entry):
    return await hass.config_entries.async_unload_platforms(entry, PLATFORMS)
