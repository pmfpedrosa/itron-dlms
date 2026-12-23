"""Association-view export without credentials or gateway addresses."""

from homeassistant.components.diagnostics import async_redact_data


async def async_get_config_entry_diagnostics(hass, entry):
    coordinator = getattr(entry, "runtime_data", None)
    return {
        "discovery_mode": entry.data.get("discovery_mode", "association"),
        "settings": async_redact_data(dict(entry.data), {"password", "host"}),
        "association_view": entry.options.get("catalog", []),
        "selected": entry.options.get("selected", []),
        "last_update_success": coordinator.last_update_success if coordinator else None,
    }
