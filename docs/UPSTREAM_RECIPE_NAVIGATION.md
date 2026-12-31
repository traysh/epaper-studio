# Upstream discussion draft — fast document navigation on EN04 Spectra 6

Not filed. Source review only; firmware not built or flashed here.

Hardware: Seeed XIAO EN04 nRF52840 Plus, 800×480 Spectra 6, OpenDisplay 3.4.0, ESPHome BLE proxy, Home Assistant native OpenDisplay (py-opendisplay 8.3.1). Application: pre-rendered recipes with hardware buttons, no custom waveforms. Measured on 3.4.0: full 40.480s; fast 28.358s; faster_warm at 27°C accepted, 26.277s total (8.152s through transfer callback and 16.523s after). Raw named-mode transmission previously took ~143s; compressed header-only START fixes that regression. 2 MiB mounted flash, 10 free slots, 192480-byte payload capacity each; native page 192000 bytes. Existing slot display full refresh, no completion or local buttons reported.

3.5.0 source appears to implement ordered navigation and slideshow on qualified Nordic MCUboot builds, and EN04 second-flash support. Could maintainers confirm the supported EN04 artifact/layout and safe migration from 3.4.0 (including authentication through HA proxies and storage ownership)? We would prefer using existing capabilities rather than duplicating them in the host or maintaining a fork.

Remaining requests/questions:
- Can a stored native page be shown with a firmware-validated named single-pass refresh mode, rather than always full? Report the accepted mode/pass count, panel temperature and completion/failure. Preserve temperature checks and periodic full refresh.
- Is named-mode compressed PIPE supported, or could a protocol extension negotiate exact mode/pass before any payload and then use windowed transfer? The current client uses guarded header-only direct START, then ACKed chunks. No silent downgrade or retry after mode refusal.
- For partial/HOLD refresh, which mode/build exposes verified previous-frame identity across stored-image display and native/external writes? A host cache alone is insufficient. We would like documented supported conditions, not bypassing safety checks. A qualified text-oriented fast waveform would be welcome only with panel-specific validation; no unsafe custom LUT requested.

Acceptance: store a short collection without overwriting existing slots, navigate forward/back/center with HA disconnected, reconnect and verify active page/identity; compare physical refresh time, ghosting and completion at allowed temperatures. Check interruption, restart and external display update. Keep capability detection and feature-gating for older firmware.
