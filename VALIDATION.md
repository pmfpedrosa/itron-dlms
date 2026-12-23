# Validation — 0.2.1

Result: **88 automated tests passed**. Static checks passed.

Runtime: Windows, Python 3.14.10, Home Assistant 2026.11.2, Gurux DLMS 1.0.204.

## Legacy handshake correction

Comparison of the successful AceVision capture and the failed Home Assistant setup
capture confirmed matching addresses and authentication values in memory. In the failed
exchange the meter acknowledged HDLC but did not send an AARE. The successful exchange
used explicit HDLC parameters, asymmetric TX/RX windows and different public initiate
parameters. Grouped HDLC mode now reproduces that successful negotiation proposal.

The generated SNRM and AARQ frames were compared in memory with the recorded successful
requests and matched byte for byte. Recorded server replies were replayed through the real
Session.connect/read path, including the identification reads preceding the groups in that
capture. All seven groups and 102 usable readings decoded successfully, with Gurux's address,
sequence and CRC checks active. The server-selected PDU limit was used after association.

A synthetic peer additionally exercises a complete handshake, negotiated PDU limits,
seven-frame windows, receiver-ready continuation and the final-bit transition after RR.
Bad CRCs and incorrect sequence numbers are still rejected. Standard association-view
and Wrapper negotiation retain their previous settings. Setup now reports whether HDLC
or the following DLMS association failed; retries preserve this stage information.

The packet captures, authentication data and measured values remain private and excluded
from both Git and release archives. Public regression fixtures use synthetic data only.
No live meter connection is claimed by this offline replay.

## SL7000 capture verification

The supplied private AceVision capture was decoded offline. TCP retransmissions were
deduplicated and segmented HDLC application replies were reassembled in memory. The
seven captured Profile Generic buffers were decoded by the real Gurux library and
passed through the new grouped discovery and polling code.

- 102 usable readings were discovered, including 46 instantaneous measurement entries.
- Unused placeholders were excluded.
- All 102 readings were scaled successfully using their returned scaler/unit fields.
- Polling all selected readings performed exactly seven buffer reads, one per container.
- The longest captured grouped reply occupied nine HDLC frames.
- Neither the capture, its authentication data, meter identifiers nor its measured values
  are included in the repository or release archive. Regression snapshots use synthetic data.

This verifies the captured layouts and decoding, not live connection establishment or
the presence of these containers on every SL7000 firmware. The grouped mode probes only
the documented seven addresses; it is not an exhaustive proprietary-object scan.

## Automated coverage

The tests cover both original association-view and grouped modes, setup and reconfiguration,
variable selection, per-meter coordinators and unique entities, group read deduplication,
column reordering, missing or ambiguous readings, changed metadata, null/non-finite values,
tariff fields, access-denied groups, credential redaction and shared-gateway serialization.
Existing config entries without a mode continue using association-view discovery.

A synthetic peer uses real Gurux HDLC frame generation and response decoding to test
segmented grouped replies, fragmented TCP input and receiver-ready requests. A separate
localhost TCP test verifies Wrapper response decoding. Home Assistant flow, options,
coordinator, sensor and diagnostics classes are real; service/meter boundaries are mocked.
The tests do not boot a complete Home Assistant installation.

## Live acceptance

1. Update through HACS and restart Home Assistant.
2. Keep a working newer meter in Association view mode and confirm its entities update.
3. Reconfigure an affected meter to SL7000 grouped reads, matching its AceVision reader
   credentials and addressing. Close AceVision/Gurux if the gateway allows one client.
4. Select known power, voltage/current, power-factor and energy readings.
5. Compare values and units with AceVision across at least two polling cycles. Verify
   whether voltage/current readings need installation-specific CT/PT factors.
6. Interrupt gateway connectivity and verify unavailability followed by recovery.
7. Confirm a second meter has independent configuration, entities and readings.

Home Assistant emits an aiohttp-inheritance deprecation warning during tests; it is
unrelated to this integration.
