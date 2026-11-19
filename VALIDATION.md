# Validation — 19 November 2026

Result: **45 automated tests passed**. Static checks and Python compilation passed.

Runtime used: Windows, Python 3.14.10, Home Assistant 2026.11.2, Gurux DLMS 1.0.204.
The 35 standalone tests also passed on Python 3.12.14.

The Home Assistant tests use the real configuration-flow, options-flow, coordinator,
sensor and diagnostics classes. Home Assistant service boundaries and the meter are
mocked for those tests; they do not boot a complete Home Assistant installation.
The network test exchanges fragmented DLMS Wrapper replies over a real localhost TCP
connection and decodes them using Gurux. HDLC framing, address composition, stream
assembly, block continuation, access modes, scaling, retry cleanup and mutual exclusion
have separate tests.

The target gateway was not reachable from the development workspace.
No successful association or register reading from the physical SL7000 is claimed.
Advanced device settings may need adjustment to match the working Gurux configuration.

First live acceptance check:

1. Install the ZIP's component on Home Assistant and restart.
2. Add Itron DLMS with your meter's connection settings; close Gurux for this test.
3. Confirm discovery completes and compare the diagnostics association view with Gurux.
4. Select a known energy register and a power/voltage register if available.
5. Compare scaled values and units with Gurux across at least two polling cycles.
6. Interrupt gateway connectivity and confirm unavailability followed by recovery.
7. Add a second meter and verify separate devices/readings and independent configuration.

One test-run warning comes from Home Assistant's HTTP application's use of aiohttp
inheritance; it is unrelated to this integration.
