"""Integration defaults. Each config entry represents one meter."""

DOMAIN = "itron_dlms"
PLATFORMS = ["sensor", "button"]
DEFAULTS = {
    "name": "Itron meter",
    "host": "192.0.2.1",
    "port": 703,
    "interface": "HDLC",
    "logical_name_referencing": True,
    "authentication": "LOW",
    "password": "",
    "password_hex": False,
    "client_address": 7,
    "logical_server": 1,
    "physical_server": 11,
    "server_address_size": 0,
    "timeout": 5.0,
    "retries": 3,
    "poll_interval": 60,
    "hdlc_max_info": 128,
    "hdlc_window": 1,
    "discovery_mode": "association",
}
