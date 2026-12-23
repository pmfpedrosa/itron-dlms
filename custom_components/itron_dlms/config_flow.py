"""Connection, association-view discovery, selection and reconfiguration."""

import asyncio

try:
    import probatio as vol
except ImportError:
    import voluptuous as vol

from homeassistant import config_entries
from homeassistant.core import callback
from homeassistant.helpers import entity_registry as er, selector

from .client import MeterAuthenticationError, MeterClient, MeterError, MeterHandshakeError, reading_rows
from .const import DEFAULTS, DOMAIN
from .model import MeterSettings, UNITS


def connection_schema(values):
    defaults = {**DEFAULTS, **values}
    schema = {}
    for key in DEFAULTS:
        marker = vol.Required(key, default=defaults[key])
        if key == "password":
            field = selector.TextSelector(selector.TextSelectorConfig(type=selector.TextSelectorType.PASSWORD))
        elif key == "interface":
            field = vol.In(["HDLC", "WRAPPER"])
        elif key == "authentication":
            field = vol.In(["NONE", "LOW"])
        elif key == "discovery_mode":
            field = selector.SelectSelector(selector.SelectSelectorConfig(options=[
                {"value": "association", "label": "Association view (existing / newer meters)"},
                {"value": "sl7000_grouped", "label": "SL7000 grouped reads (AceVision style)"},
            ], mode=selector.SelectSelectorMode.DROPDOWN))
        elif key == "server_address_size":
            field = vol.In([0, 2, 4])
        elif isinstance(DEFAULTS[key], bool):
            field = bool
        elif isinstance(DEFAULTS[key], int):
            field = vol.Coerce(int)
        elif isinstance(DEFAULTS[key], float):
            field = vol.Coerce(float)
        else:
            field = str
        schema[marker] = field
    return vol.Schema(schema)


def register_schema(catalog, selected):
    options = []
    for row in reading_rows(catalog):
        unit = UNITS.get(row.get("unit"), (None, None))[0] or ""
        warning = " [scaler unavailable]" if row.get("metadata_error") else ""
        source = f" · group {row['container_obis']}" if row.get("container_obis") else ""
        label = (f"{row['obis']} · {row['description'] or row['type']} · "
                 f"{row['attribute_name']} ({row['attribute']}) {unit}{warning}{source}")
        options.append({"value": row["key"], "label": label})
    allowed = {item["value"] for item in options}
    return vol.Schema({
        vol.Required("selected", default=[key for key in selected if key in allowed]):
            selector.SelectSelector(selector.SelectSelectorConfig(
                options=options, multiple=True, mode=selector.SelectSelectorMode.DROPDOWN)),
    })


class DiscoveryFlow:
    """Keep lengthy association/scaler reads out of HTTP form requests."""

    _scan_task = None
    _scan_error = None
    _catalog = None
    _settings = None
    _selected = None

    async def _scan(self):
        try:
            self._catalog = await self._read_catalog()
            self._scan_error = None
        except MeterAuthenticationError:
            self._scan_error = "invalid_auth"
        except MeterHandshakeError as err:
            self._scan_error = "association_failed" if err.phase == "association" else "hdlc_failed"
        except MeterError:
            self._scan_error = "cannot_connect"

    async def _read_catalog(self):
        client = MeterClient(MeterSettings.from_dict(self._settings))
        return await self.hass.async_add_executor_job(client.discover)

    async def async_step_discover(self, user_input=None):
        if self._scan_task is None:
            self._scan_task = self.hass.async_create_task(self._scan())
        if not self._scan_task.done():
            return self.async_show_progress(step_id="discover", progress_action="discovering",
                                            progress_task=self._scan_task)
        self._scan_task.result()
        self._scan_task = None
        return self.async_show_progress_done(next_step_id="connection" if self._scan_error else "registers")

    async def async_step_registers(self, user_input=None):
        errors = {}
        if user_input is not None:
            selected = user_input.get("selected", [])
            allowed = {row["key"] for row in reading_rows(self._catalog)}
            if not set(selected) <= allowed:
                errors["base"] = "invalid_selection"
            else:
                self._selected = selected
                return self._finish()
        return self.async_show_form(
            step_id="registers", errors=errors,
            data_schema=register_schema(self._catalog, self._selected or []),
            description_placeholders={"count": str(len(self._catalog)),
                                      "readings": str(len(reading_rows(self._catalog)))},
        )

    async def async_step_connection(self, user_input=None):
        errors = {"base": self._scan_error} if self._scan_error else {}
        self._scan_error = None
        if user_input is not None:
            try:
                settings = MeterSettings.from_dict(user_input)
            except (ValueError, UnicodeError):
                errors["base"] = "invalid_settings"
            else:
                for entry in self.hass.config_entries.async_entries(DOMAIN):
                    if entry.entry_id != getattr(self, "_editing_entry_id", None):
                        if MeterSettings.from_dict(entry.data).identity == settings.identity:
                            errors["base"] = "already_configured"
                            break
                else:
                    self._settings = settings.to_dict()
                    return await self.async_step_discover()
        return self.async_show_form(step_id="connection", errors=errors,
                                    data_schema=connection_schema(user_input or self._settings or {}))

    async def async_remove(self):
        if self._scan_task and not self._scan_task.done():
            self._scan_task.cancel()
            try:
                await self._scan_task
            except asyncio.CancelledError:
                pass


class ItronConfigFlow(DiscoveryFlow, config_entries.ConfigFlow, domain=DOMAIN):
    VERSION = 1

    @staticmethod
    @callback
    def async_get_options_flow(config_entry):
        return ItronOptionsFlow()

    async def async_step_user(self, user_input=None):
        return await self.async_step_connection(user_input)

    def _finish(self):
        return self.async_create_entry(title=self._settings["name"], data=self._settings,
                                       options={"catalog": self._catalog, "selected": self._selected})

    async def async_step_reauth(self, entry_data):
        self._settings = dict(entry_data)
        self._editing_entry_id = self.context["entry_id"]
        self._selected = list(self._get_reauth_entry().options.get("selected", []))
        return await self.async_step_connection()

    async def async_step_reconfigure(self, user_input=None):
        entry = self._get_reconfigure_entry()
        self._editing_entry_id = entry.entry_id
        self._settings = dict(entry.data)
        self._selected = list(entry.options.get("selected", []))
        return await self.async_step_connection(user_input)

    def async_create_entry(self, *, title, data, options=None, **kwargs):
        if "entry_id" in self.context and self.context.get("source") in ("reconfigure", "reauth"):
            entry = self.hass.config_entries.async_get_entry(self.context["entry_id"])
            prune_entities(self.hass, entry, options["selected"])
            return self.async_update_reload_and_abort(entry, title=title, data=data, options=options)
        return super().async_create_entry(title=title, data=data, options=options or {}, **kwargs)


@callback
def prune_entities(hass, entry, selected):
    """Remove deselected sensor registrations; reselecting keeps deterministic IDs."""
    keep = {f"{entry.entry_id}:{key}" for key in selected}
    registry = er.async_get(hass)
    for entity in er.async_entries_for_config_entry(registry, entry.entry_id):
        if entity.domain == "sensor" and entity.unique_id not in keep:
            registry.async_remove(entity.entity_id)


class ItronOptionsFlow(DiscoveryFlow, config_entries.OptionsFlow):
    async def async_step_init(self, user_input=None):
        entry = self.config_entry
        self._settings = dict(entry.data)
        self._editing_entry_id = entry.entry_id
        self._catalog = list(entry.options.get("catalog", []))
        self._selected = list(entry.options.get("selected", []))
        return self.async_show_menu(step_id="init", menu_options=["registers", "rediscover"])

    async def async_step_rediscover(self, user_input=None):
        return await self.async_step_discover()

    async def _read_catalog(self):
        coordinator = getattr(self.config_entry, "runtime_data", None)
        if coordinator is not None:
            return await coordinator.async_discover()
        return await super()._read_catalog()

    # On rediscovery failure return a retry form, never silently change credentials.
    async def async_step_connection(self, user_input=None):
        if user_input is not None:
            self._scan_error = None
            return await self.async_step_discover()
        return self.async_show_form(step_id="connection", data_schema=vol.Schema({}),
                                    errors={"base": self._scan_error or "cannot_connect"})

    def _finish(self):
        prune_entities(self.hass, self.config_entry, self._selected)
        return self.async_create_entry(title="", data={"catalog": self._catalog, "selected": self._selected})
