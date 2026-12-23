# Itron DLMS for Home Assistant

Custom integration for reading one or more DLMS/COSEM energy meters over TCP, including
Itron/Actaris SL7000 meters behind a transparent Sparklet Ethernet gateway. No MQTT,
broker or add-on is required. Both standard association-view discovery and an AceVision-style
SL7000 grouped-read mode are supported. Grouped decoding was verified offline against a
supplied SL7000 capture; live compatibility must be confirmed on your network.

## Install with HACS

1. Open **HACS → ⋮ → Custom repositories**.
2. Add `https://github.com/pmfpedrosa/itron-dlms` with type **Integration**.
3. Find **Itron DLMS** in HACS and download it.
4. Restart Home Assistant.
5. Open **Settings → Devices & services → Add integration → Itron DLMS**.
6. Enter the meter's gateway address, port, credentials and DLMS settings, then select
   the registers to poll after discovery completes.

This repository supports HACS installation as a **custom repository**. Publication on
GitHub does not automatically include it in HACS's default searchable catalogue.

## Install manually

1. Extract the supplied ZIP. Copy `custom_components/itron_dlms` into your Home Assistant
   configuration directory, giving `/config/custom_components/itron_dlms/manifest.json`.
   Do not copy the outer project directory into `custom_components`.
2. Restart Home Assistant. It installs the pinned `gurux-dlms` Python dependency.
3. Open **Settings → Devices & services → Add integration → Itron DLMS**.
4. Enter the connection settings and submit. Discovery runs with a progress indicator;
   a large association view can take several minutes. Close Gurux during the first test
   if your gateway only accepts one connection.
5. Search the discovered readings by OBIS or description, choose the required registers,
   and submit. Selected readings appear as native sensors under the meter's device.
6. Add another instance of **Itron DLMS** for each additional meter, changing its endpoint
   and addresses as needed. Polling and errors are independent for each meter.

Requires a modern Home Assistant release with config-entry reconfiguration and runtime
data support. Development API target: Home Assistant 2026.11.2; use that release or newer
for initial deployment. Both HACS custom-repository and manual installations use the
same integration files.

## Connection defaults

Copy your working Gurux settings into the connection form. The IP address below is a
documentation example and must be replaced. No meter credentials are bundled.

| Setting | Initial default |
| --- | --- |
| Name | Itron meter |
| Example IP / port | 192.0.2.1 / 703 |
| Transport | TCP, direct HDLC framing |
| Referencing | Logical Name |
| Authentication | LOW (SL7000 End Customer) |
| Password format | ASCII |
| Client address | 7 |
| Logical / physical server | 1 / 11 |
| HDLC address size | Automatic |
| Reply timeout / retries | 5 seconds / 3 retries |
| Polling | 60 seconds |
| HDLC max information / window | 128 / 1 (chosen defaults) |
| Discovery mode | Association view |

The password field is initially empty. Enter the password separately for every meter.
It is stored in Home Assistant's
config entry and is excluded from integration diagnostics. It is never logged by this
integration. Protect Home Assistant configuration files and backups as usual.

Automatic HDLC addressing combines logical and physical server addresses with Gurux's
`getServerAddress`. An explicit four-byte address size also changes address composition;
it is not just padding. Discovery may require matching the frame/address settings on
Gurux's advanced tabs. In Wrapper mode the logical-server
field is used directly as the Wrapper destination; the physical-server field is ignored
by the protocol. No IEC optical/serial handshake, gateway login protocol or serial-port
configuration is attempted.

## Discovery and selection

Each meter has its own **Discovery mode**, selected in its connection settings:

- **Association view (existing / newer meters)** keeps the original discovery and polling.
  Existing installations default to this mode and retain their selected sensors.
- **SL7000 grouped reads (AceVision style)** reads a fixed set of seven known SL7000
  snapshot containers, then lists the individual variables actually returned by that meter.
  It does not depend on a complete association view. This is intended for older meters
  where standard discovery exposes very few readings.

### Enable grouped reads on an existing meter

1. Update **Itron DLMS** in HACS and restart Home Assistant.
2. Open **Settings → Devices & services → Itron DLMS**, find the affected meter and choose
   **Reconfigure** from its menu.
3. Set **Discovery mode** to **SL7000 grouped reads (AceVision style)**.
4. Match that meter's AceVision reader credentials and addresses. The inspected capture uses
   **client 3**, **LOW authentication**, **Logical Name referencing**, and **4-byte HDLC server
   addressing**. Its server address decomposes to logical **1**, physical **17**; these are
   examples from one meter, not defaults guaranteed for every installation. Enter the
   actual Sparklet IP and meter password. Selecting a mode does not silently change other settings.
5. Submit, wait for the groups to be read, select the desired variables and save.

Mode changes use different source identifiers: select the new grouped readings during
reconfiguration. Existing association-view sensors are not automatically mapped to grouped
sensors, because the two sources need not have identical meanings or availability.

### Association-view mode

Setup reads the association view using the configured credentials. Access is limited to
what that association advertises. All returned objects, descriptions and exposed attribute
access rights are cached. Gurux supplies standard OBIS descriptions where possible;
manufacturer-specific descriptions may be missing.

The selection list includes readable value attributes from:

- Data (class 1), attribute 2; scalar values only.
- Register (class 3), attribute 2.
- Extended register (class 4), attribute 2.
- Demand register (class 5), current average (2) and last average (3).

Other objects remain visible in the **Download diagnostics** JSON export but are not
selectable as sensors in association-view mode. Clock objects, event tables and arbitrary
structured attributes are not polled. Data objects returning structures are marked unavailable rather than flattened
or converted to a misleading sensor value. Binary Data values are shown as hexadecimal.

Discovery reads register scaler/unit metadata, not every register's current value.
An advertised-readable value can still be rejected by the meter at polling time.
If scaler metadata is denied, the register remains selectable with a warning, but numeric
readings are unavailable until a successful rediscovery provides that metadata. No unit
or scale is guessed. Rediscover after changing meter programming or access permissions.

### SL7000 grouped-read mode

Since **0.2.1**, grouped mode over HDLC also reproduces the legacy AceVision
connection proposal: explicit link parameters, a receive window of seven frames,
normal-priority requests and the captured application conformance/PDU proposal.
The server's returned PDU size is used after association. The configured HDLC window
sets the transmit window in this mode; the compatibility receive window is seven.
Association-view mode and Wrapper transport keep their original negotiation.
The compatibility handling retains Gurux's address, sequence and CRC validation.

The seven supported containers are COSEM Profile Generic objects (class 7), attribute 2:

| Container OBIS | Measurement group |
| --- | --- |
| `255.255.98.133.2.255` | Energy totals |
| `255.255.98.133.1.255` | Tariff energy |
| `1.1.98.128.3.255` | Active, reactive and apparent power |
| `1.1.98.128.5.255` | Power factors |
| `1.1.98.128.4.255` | Phase currents and voltages |
| `1.1.98.128.2.255` | Neutral current and voltage |
| `1.1.98.128.1.255` | Phase angles |

Each supported snapshot row contains columns with an OBIS code, raw value, scaler exponent
and unit. Discovery decodes those columns into selectable sensors. Tariff columns may carry
two extra fields, which are not exposed. Unused-channel placeholders and ambiguous duplicate
OBIS entries are excluded. History tables with multiple rows or unknown layouts are rejected.

Unavailable or unsupported groups do not hide other successfully decoded groups. If none
can be read, setup fails without saving an empty discovery. Diagnostics records the outcome
for each group. This discovers the variables inside these known containers; it does not
claim to discover every proprietary container or every firmware's variable set.

Polling reads only containers needed by the selected sensors, once each per meter per cycle.
Values are matched by OBIS within their source container, so column reordering does not swap
sensor readings. A missing variable, ambiguous duplicate or changed scaler/unit is marked
unavailable; use **Configure → Rediscover variables** after programming changes. No values
from an earlier poll are retained as if they were current. Standard transport/protocol failures
still make the whole meter unavailable until a successful retry.

Scalers and units come from each returned measurement. Power-factor values use their
reported fractional scale. CT/PT factors are not inferred: some installations expose
secondary current/voltage values while power/energy are already primary values. Compare
with AceVision before relying on installation-specific readings.

Open **Configure** to change the selected readings or repeat discovery. Open the integration
entry's menu and choose **Reconfigure** to change the connection settings or polling interval.
Reconfiguration tests the new settings through discovery before saving them. Deselecting
a reading removes its entity registration. Home Assistant controls historical data retention;
renamed entity names/customizations may need to be reapplied if it is selected again.

## Polling and Home Assistant entities

Each cycle opens one connection, establishes the association, reads the selected attributes
sequentially, and closes the connection. Discovery is not repeated every cycle. Retries
start a fresh connection to avoid reusing an uncertain HDLC sequence. A meter has at most
one operation active, including when an awaiting task is cancelled. Different meters can
operate concurrently. Discovery has a 600-second overall budget and polling a 120-second
budget; socket timeouts and retries share these budgets. Polling cannot overlap itself,
so intervals are targets, not guarantees when a gateway is slow.

Individual DLMS access errors mark only that register unavailable. Transport/protocol
failures mark the whole meter's readings unavailable and the next cycle retries. A
diagnostic **Read now** button requests an immediate coordinated poll. With no readings
selected, there is no periodic meter traffic. The integration issues no register writes,
resets, clock changes or control-method calls.

Raw numeric values are scaled once using the meter's scaler. Known units receive native
Home Assistant units/device classes. Standard cumulative import/export active-energy
registers (OBIS `1.*.1.8.*.*` and `1.*.2.8.*.*`, class 3/4 or supported grouped values) receive `total_increasing` and
are eligible for Home Assistant's Energy dashboard. Demand/net/interval readings are not
automatically treated as cumulative energy. Verify units and values against Gurux before
relying on statistics; CT/PT or installation-specific factors are not invented or applied.

## Troubleshooting

- If 0.2.0 completes the HDLC link but setup fails before any variable reads,
  update to **0.2.1**. Capture comparison found different association proposals
  between AceVision and the original grouped implementation. Setup now distinguishes
  HDLC negotiation failure from a DLMS association that did not complete.
- Confirm Home Assistant itself can reach the meter's gateway IP and TCP port.
- Compare HDLC versus Wrapper, client address, logical/physical server and address size
  with the working Gurux configuration. TCP alone does not imply Wrapper framing.
- Check the password and authentication level. This version supports NONE and LOW;
  HLS, ciphering and invocation-counter management are not implemented.
- Use **Download diagnostics** for the complete cached association view, including object
  class, version, short name, attributes, advertised access and selectable readings.
  In grouped mode this exports the probed groups, decoded variable definitions and discovery
  errors. Password and host are redacted; meter OBIS descriptions remain present.
- Register attributes include `obis`, `cosem_class`, `attribute`, `scaler`, `dlms_unit` and
  `read_error`. Grouped sensors also expose `container_obis` and `read_mode`. A denied
  attribute or grouped buffer can coexist with working readings from the same meter.

## Development and validation

The standalone tests run on Python 3.12+ with the real pinned Gurux library:

```sh
python -m pip install gurux-dlms==1.0.204 pytest pytest-asyncio ruff
python -m pytest tests/unit -q
ruff check custom_components tests
```

Home Assistant integration tests are in `tests/ha`, use real Home Assistant config flows
and coordinators, and require its supported Python/runtime dependencies. A localhost TCP
test uses real Gurux response decoding with fragmented packets. Other tests cover access
rights, scaling, isolation, retries, cleanup and serialization. Neither automated tests
nor a successful package build establish compatibility with a physical SL7000; that
requires the installation test above.

Protocol reference: [Gurux Python](https://github.com/Gurux/Gurux.DLMS.Python).
Gurux is licensed under GPLv2; this integration is distributed under GPLv2 as well.
