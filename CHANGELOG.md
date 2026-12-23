# Changelog

## 0.2.1

- Match AceVision's public legacy association parameters in SL7000 grouped HDLC mode.
- Send explicit HDLC limits and separate TX/RX windows; receive seven-frame bursts.
- Use normal-priority grouped requests and adopt the server's negotiated PDU limit.
- Handle the final-bit transition after receiver-ready without disabling Gurux's
  sequence, address or CRC checks.
- Distinguish HDLC handshake failures from incomplete DLMS associations during setup.
- Keep association-view and Wrapper negotiation unchanged.

The failed HA capture completed the HDLC link but received no AARE. The successful
AceVision capture used the same addresses and credentials with different public
negotiation parameters. The fix is verified offline; live meter acceptance is pending.

## 0.2.0

- Add an optional SL7000 grouped-read mode using AceVision-style Profile Generic buffers.
- Discover individual variables, scalers and units from seven known measurement groups.
- Select individual sensors while polling each required group only once per cycle.
- Support power factors, phase angles, current, voltage, power, energy totals and tariffs.
- Isolate unsupported groups and unavailable readings; detect missing values and metadata changes.
- Keep association-view discovery as the default for all existing meters.
- Support separate modes, settings and selections for multiple meters in one installation.
- Exclude private packet captures from Git and published releases.

Validated against the supplied capture offline and automated regressions. Live acceptance on
the target meters is still required; transformer ratios are not inferred or applied.

## 0.1.0

- Native Home Assistant integration with no MQTT dependency.
- Independent configuration and polling for multiple meters.
- DLMS/COSEM association-view discovery and cached register selection.
- HDLC or Wrapper over TCP, with NONE or LOW authentication.
- Register scaling, native sensor metadata and selective energy statistics support.
- Reconfiguration, rediscovery, manual refresh and redacted diagnostics.
- HACS custom-repository installation support and bundled brand icon.

Initial release. Physical SL7000 compatibility still requires validation on the target network.
