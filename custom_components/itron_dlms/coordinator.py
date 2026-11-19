"""One poll transaction for all selected registers of a meter."""

import asyncio
from datetime import timedelta
import logging

from homeassistant.exceptions import ConfigEntryAuthFailed
from homeassistant.helpers.update_coordinator import DataUpdateCoordinator, UpdateFailed

from .client import MeterAuthenticationError, MeterError, reading_rows
from .const import DOMAIN

LOGGER = logging.getLogger(__name__)


class MeterCoordinator(DataUpdateCoordinator):
    def __init__(self, hass, entry, client):
        super().__init__(hass, LOGGER, config_entry=entry, name=f"{DOMAIN}_{entry.entry_id}",
                         update_interval=timedelta(seconds=client.settings.poll_interval))
        self.entry = entry
        self.client = client
        self.lock = asyncio.Lock()
        self.catalog = entry.options.get("catalog", [])
        selected = set(entry.options.get("selected", []))
        self.rows = [row for row in reading_rows(self.catalog) if row["key"] in selected]

    async def _async_update_data(self):
        async with self.lock:
            try:
                return await self.hass.async_add_executor_job(self.client.poll, self.rows)
            except MeterAuthenticationError as err:
                raise ConfigEntryAuthFailed("Meter rejected the association") from err
            except MeterError as err:
                raise UpdateFailed("Cannot read the meter; check connection and DLMS settings") from err

    async def async_discover(self):
        """Serialize discovery with polling, leaving saved selections unchanged."""
        async with self.lock:
            return await self.hass.async_add_executor_job(self.client.discover)
