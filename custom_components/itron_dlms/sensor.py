"""Native register sensors, grouped under their meter."""

from homeassistant.components.sensor import SensorEntity
from homeassistant.helpers.entity import DeviceInfo
from homeassistant.helpers.update_coordinator import CoordinatorEntity

from .const import DOMAIN
from .model import sensor_metadata


async def async_setup_entry(hass, entry, async_add_entities):
    coordinator = entry.runtime_data
    async_add_entities(MeterSensor(coordinator, row) for row in coordinator.rows)


def meter_device(entry):
    return DeviceInfo(identifiers={(DOMAIN, entry.entry_id)}, name=entry.data["name"],
                      manufacturer="Itron / Actaris", model="DLMS/COSEM meter")


class MeterSensor(CoordinatorEntity, SensorEntity):
    _attr_has_entity_name = True

    def __init__(self, coordinator, row):
        super().__init__(coordinator)
        self.row = row
        self._attr_unique_id = f"{coordinator.entry.entry_id}:{row['key']}"
        suffix = f" {row['attribute_name']}" if row["class_id"] == 5 else ""
        self._attr_name = f"{row['description'] or row['type']} {row['obis']}{suffix}"
        self._attr_device_info = meter_device(coordinator.entry)
        unit, device_class, state_class = sensor_metadata(row)
        self._attr_native_unit_of_measurement = unit
        self._attr_device_class = device_class
        self._attr_state_class = state_class

    @property
    def available(self):
        reading = (self.coordinator.data or {}).get(self.row["key"])
        return super().available and reading is not None and reading["error"] is None

    @property
    def native_value(self):
        return (self.coordinator.data or {}).get(self.row["key"], {}).get("value")

    @property
    def extra_state_attributes(self):
        reading = (self.coordinator.data or {}).get(self.row["key"], {})
        attributes = {"obis": self.row["obis"], "cosem_class": self.row["class_id"],
                "attribute": self.row["attribute"], "scaler": self.row.get("scaler"),
                "dlms_unit": self.row.get("unit"), "read_error": reading.get("error")}
        if self.row.get("source") == "sl7000_grouped":
            attributes["container_obis"] = self.row["container_obis"]
            attributes["read_mode"] = "sl7000_grouped"
        return attributes
