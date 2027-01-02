# Reviewed contracts

- Home Assistant 2026.12.3 native `opendisplay` manifest and implementation: https://github.com/home-assistant/core/tree/2026.12.3/homeassistant/components/opendisplay — native upload uses `runtime_data.upload_task`, connectable BLEDevice, native encryption key and legacy upload. Dependency 8.3.1. Default fit contain, tone 0, explicit Floyd–Steinberg in our baseline.
- https://github.com/OpenDisplay/py-opendisplay/blob/main/docs/image-pipeline.md — preparation, enums and preview.
- https://github.com/OpenDisplay/py-opendisplay/blob/main/docs/drive-modes.md — firmware-provided drive modes, prepared frames, temperature substitutions.
- https://github.com/OpenDisplay/py-opendisplay/blob/main/src/opendisplay/device/imaging.py — prepare_image and prepare_drive_mode signatures, only supported multipass knobs.
- https://github.com/OpenDisplay/py-opendisplay/blob/main/src/opendisplay/device/facade.py — prepared single-pass upload.
- https://github.com/OpenDisplay/py-opendisplay/blob/main/docs/palettes.md — fixed ink index and measured palette creation.
- https://github.com/paperlesspaper/epdoptimize — JS reference for a future processing engine, not included or used by v0.1.0.
- https://developers.home-assistant.io/docs/frontend/custom-ui/custom-panel/ and https://contributors.home-assistant.io/frontend/custom-ui/panel/ — frontend panel.

Review date: 2026-12-28. Library main is not guaranteed identical to Core's pinned release; exact installed wheel is not available in the offline development container. No dependency is downloaded at runtime by Studio itself.

## v0.1.1 pinned-release audit
- https://github.com/home-assistant/core/blob/2026.12.3/homeassistant/components/opendisplay/services.yaml — snake_case names.
- https://github.com/OpenDisplay/py-opendisplay/blob/v8.3.1/src/opendisplay/device/imaging.py — `prepare_image` without custom palette, `prepare_multipass`, fitting, DBS, encoding.
- https://github.com/OpenDisplay/py-opendisplay/blob/v8.3.1/src/opendisplay/device/api.py — `DisplayView.show` compression and transaction/drive_write path. Private bridge version-gated to 8.3.1; no firmware writes.
- https://github.com/OpenDisplay/py-opendisplay/blob/v8.3.1/src/opendisplay/palettes/ideal_bwgbry.json — confirmed six-ink order.
- Real dependency test added to CI, not executed in offline container.

## v0.1.2 audit
- Core 2026.12.3 native setup creates a device registry record using the native entry ID and stores the interrogated `GlobalConfig` in `entry.runtime_data.device_config`: https://github.com/home-assistant/core/blob/2026.12.3/homeassistant/components/opendisplay/__init__.py
- 8.3.1 single-pass preparation and preview accept config-shaped data (`displays`, `display_panels`, dimensions, rotation, colour scheme, panel IC, ppi). Offline simulation uses those same code paths, not a separate dithering implementation. https://github.com/OpenDisplay/py-opendisplay/blob/v8.3.1/src/opendisplay/device/imaging.py
- `BWGBRY=4`, `BWGBRY_SPLIT=8` in https://github.com/OpenDisplay/py-opendisplay/blob/v8.3.1/src/opendisplay/models/enums.py. No wire data from the synthetic profile may be transmitted. `prepare_multipass` in that pinned version rejects non-BWRY16 schemes; no proof of Spectra 6 colour24 support in that release.

### Compressed drive sequences (v0.1.4)
- https://github.com/OpenDisplay/py-opendisplay/blob/v8.3.1/src/opendisplay/models/panel_drive.py — 37-byte display-mode header `<BB12sBBbbB8s8sH`; unmasked sequence length.
- https://github.com/OpenDisplay/py-opendisplay/blob/v8.16.0/src/opendisplay/models/panel_drive.py — bit 15 marks compressed sequence, lower 15 bits are stored length; newer parser inflates bounded raw DEFLATE. No code from that parser is vendored in v0.1.4.
- https://github.com/OpenDisplay/py-opendisplay/blob/v8.3.1/src/opendisplay/models/config.py — `display_modes` reparses `length_prefixed_packets` on each access; cache in Studio discovery only, not for physical uploads.

### v0.1.5 local Spectra bridge
- https://github.com/OpenDisplay/py-opendisplay/blob/v8.16.0/src/opendisplay/models/panel_drive.py — mode header length mask, bounded raw DEFLATE, 0xB0 `<BBBB` header / `<Hhhh` entries, 3-bit codes flag, media-relative Lab.
- https://github.com/OpenDisplay/py-opendisplay/blob/v8.16.0/src/opendisplay/encoding/multipass.py — per-pass native codes, no palette remap, four-bit Spectra frames.
- https://github.com/OpenDisplay/py-opendisplay/blob/v8.3.1/src/opendisplay/encoding/images.py — `encode_4bpp(...,bwgbry_mapping=False,half_planes=...)` native nibble packing.
- https://github.com/OpenDisplay/py-opendisplay/blob/v8.3.1/src/opendisplay/device/drive_write.py — header-only START with `stream=None`, checks actual mode index and pass count before sending chunks. No firmware or library modifications; this bridge is an independent narrow compatibility implementation, not a full port of the newer library.

### v0.1.6 calibration range audit
- https://raw.githubusercontent.com/OpenDisplay/py-opendisplay/v8.16.0/src/opendisplay/models/panel_drive.py — entries are `<Hhhh`, with pass codes extracted by shift/mask. No nine-bit total restriction, lightness clamp or duplicate-code rejection.
- https://raw.githubusercontent.com/OpenDisplay/py-opendisplay/v8.16.0/src/opendisplay/encoding/multipass.py — media-relative D50 Lab can represent colours lighter than paper white, no normalization to the lightest entry; the per-pass codes use only the selected bits. Local parser now preserves the full fields. Older palette fallback still an approximation, not a port of newer colour science.


## v0.1.9 contracts
- Native HA sensor metadata: https://github.com/home-assistant/core/blob/2026.12.3/homeassistant/components/opendisplay/sensor.py and HA entity registry device association; device temperature is not guaranteed to be panel temperature.
- py-opendisplay 8.3.1 imaging and palette contracts: https://github.com/OpenDisplay/py-opendisplay/tree/v8.3.1/src/opendisplay ; native ink order from ideal_bwgbry palette; fitted reference uses same fitting/rotation as prepared frame.
- epaper-dithering 7.0.1 Palette preview_rgb/from_srgb/from_absolute_lab, media-relative Lab in newer library: https://pypi.org/project/epaper-dithering/7.0.1/ ; optional Bradford adapter is local math, not a new firmware palette.
- EPDOptimize 1.4.2 original package: https://github.com/paperlesspaper/epdoptimize ; unavailable to download in offline environment, external device-colour PNG path only. No package substitution or fabricated benchmark.

## v0.2.0
- Original EPDOptimize package 1.4.2 and source commit supplied by user; distribution provenance, SHA256SUMS, license and RgbQuant notice in `custom_components/epaper_studio/frontend/epdoptimize-1.4.2/`. Upstream 72 tests executed against supplied dist/source; no modifications to upstream ESM or assets. Node CanvasLike integration tests execute exact library, not a reimplementation. Browser CI separate.
- HA 2026.12.3 `homeassistant/components/http/server.py` `async_register_static_paths` supports both directories and files. Only static code/assets served here, never private images. Versioned module path keeps cache separate from native panel.

## v0.2.1
- Same vendored 1.4.2 release and checksum manifest as v0.2.0; original `ditherImage`, `replaceColors`, preset/auto engine and supported WASM paths. Independent adapter uses unique appearance entries and index markers, not upstream Spectra35 firmware. Dynamic range and edge options are documented in original `src/dither/dither.ts` / `processing.ts`. Local block search, neutral correction, firmware profile conversion and mixture diagnostics are Studio extensions, not upstream EPDOptimize algorithms. Existing pinned 8.3.1 bridge and drive_write contract unchanged.

## v0.3.0
- Native HA 2026.12.3 `homeassistant/components/opendisplay/event.py`: emits legacy button_down/up plus standardized press_start/end; debounce the duplicate, ignore release. https://github.com/home-assistant/core/blob/2026.12.3/homeassistant/components/opendisplay/event.py
- Firmware storage tracking: https://github.com/OpenDisplay/Firmware_Unified/issues/168 — nRF52840 slot store, host support missing, new firmware 3.5 planned; read-only probe limited to 3.4.0.
- `py-opendisplay` v8.3.1 facade `send_raw(frame, reply=True, timeout=10)` is big-endian two-byte command and returns unchecked bytes. No raw public service. https://github.com/OpenDisplay/py-opendisplay/blob/v8.3.1/src/opendisplay/device/facade.py

### v0.3.3 HA automation API audit
- HA 2026.12.3 `core.py`: `SupportsResponse.OPTIONAL` / `ONLY`,
  `ServiceCall.return_response`, `HomeAssistant(config_dir)`.
- `helpers/update_coordinator.py`: `config_entry`, `always_update=False`,
  `async_config_entry_first_refresh`, coordinator entity lifecycle.
- `components/camera/__init__.py`: `async_get_image(hass, entity_id, timeout=...)`
  returns Image with bytes in `content`. Existing media_source local path
  resolution reused. No arbitrary URL fetch.
- HA 2026.12.3 requires Python >=3.14.2; separate CI uses 3.14. Local runtime
  3.13 cannot execute real HA or the pinned OpenDisplay dependency; unit tests
  use explicit doubles. HA native sensor entity registry association is not a
  new OpenDisplay config entry or new BLE device.

### v0.3.6 named-mode contract

- https://github.com/OpenDisplay/py-opendisplay/blob/v8.3.1/src/opendisplay/device/drive_write.py — header-only start with stream=None, response validates actual mode/pass count before send_data_chunks, then refresh completion. Mode object requires name, mode_index, passes, temperature window; same pinned private bridge as Colour24. No compression inline on experimental named path.
- https://github.com/OpenDisplay/py-opendisplay/blob/v8.3.1/src/opendisplay/models/panel_drive.py — 0xff inherits scheme, 0xAE wire head.
- https://github.com/OpenDisplay/py-opendisplay/blob/main/src/opendisplay/models/panel_drive.py — 2.9 tail flags and hold mask, compressed sequence length bit.
- https://github.com/OpenDisplay/py-opendisplay/blob/main/docs/drive-modes.md — prior-frame etag requirement for differential/HOLD/RECT; unavailable on pinned bridge.

### v0.3.7 pinned protocol audit
- https://github.com/OpenDisplay/py-opendisplay/blob/v8.3.1/src/opendisplay/device/drive_write.py — compressed named START normally includes pixels before ACK; Studio isolates a header-only bridge using upstream builder/parser/timeouts. `send_data_chunks` auto-END is uncompressed only; compressed path requires explicit END. `facade.py` transaction reentrant per task and `read_firmware_version` returns dict.
- https://github.com/OpenDisplay/Firmware_Unified/blob/3.4.0/shared/core/od_xfer_direct.c — both ordinary compressed START and named adopt accept zero inline bytes and later DATA; explicit END. No patched firmware.
- https://github.com/OpenDisplay/Firmware_Unified/blob/3.4.0/shared/protocol/opendisplay_protocol.h — image store opcodes, slot geometry, CRC32 over inflated payload, PRELOAD arm and queue-only DISPLAY.
- https://github.com/OpenDisplay/Firmware_Unified/blob/3.4.0/targets/nordic-zephyr/src/od_cmd_flash.c — actual Nordic implementation (protocol header target annotations lag implementation); INFO/LIST/PRELOAD/DISPLAY exist, ACTION_INFO/FIRE NACK. No autonomous navigation in tested target/version.

## 3.5.0 firmware review (2026-12-31)

- https://github.com/OpenDisplay/Firmware_Unified/releases/tag/3.5.0 — stable release, commit 9aa463f. Nordic SPIM1 8MHz, faster slot deletion, short button presses, store validation. Qualified Nordic MCUboot build includes `OD_CAP_SLIDESHOW`, `OD_STORE_SLIDESHOW`, `OD_STORE_ORDERED_NAV`; source contains EN04 U5 ZB25VQ32D (4 MiB) in addition to module P25Q16H (2 MiB). Build/layout and actual flash probing must confirm before use. Source is not confirmation of the user's installed device capacity.
- https://github.com/OpenDisplay/Firmware_Unified/tree/3.5.0 — review Nordic store and button/action runner, storage display, identity and upgrade/auth contracts. Do not treat qualified features as universal. No automatic storage adoption, format or erase. Preserve existing claim/key; 3.5 changes authentication; single-write HELLO/FINISH requires sufficient MTU (>=89 per upstream upgrade notes). Validate actual HA native dependency/proxy and supported upgrade/recovery path before upgrade; do not override HA dependency or reset/reclaim to force success.
- https://github.com/OpenDisplay/py-opendisplay/tree/v8.3.1 — current pinned contract for this integration. Named drive mode direct transfer uses START 0x85 and ACKed chunks; conventional uploads may use PIPE depending on capabilities. No proven guarded named-mode PIPE path. Header-only compressed START and verification maintained. Partial etags in some APIs do not imply named HOLD compatibility, particularly `partialcool` outside 15–24°C. No unsafe custom LUT.

### v0.3.9 migration references (checked 2026-12-31)
- https://github.com/OpenDisplay/Firmware_Unified/releases/tag/3.5.0 (9aa463f)
- https://github.com/OpenDisplay/Firmware_Unified/blob/3.5.0/docs/UPGRADING.md — security, storage compatibility, MCUboot/USB recovery.
- https://github.com/OpenDisplay/Firmware_Unified/blob/3.5.0/docs/RELEASE_ARTEFACTS.md — xiao_nrf52840 release assets and checksum contract.
- https://github.com/OpenDisplay/Firmware_Unified/blob/3.5.0/shared/protocol/opendisplay_protocol.h — protocol 4.2 sections 13–14; qualified LIST/INFO/SLIDESHOW_INFO parser contract.
- https://github.com/OpenDisplay/py-opendisplay/blob/v8.3.1/src/opendisplay/device/security.py — status and session fields; _conn.max_frame is a transport budget, not an actual MTU measurement.
- https://github.com/OpenDisplay/py-opendisplay/blob/v8.16.0/docs/cli.md — backup-config and info CLI. No claim v2 support in released clients.
- https://github.com/home-assistant/core/blob/2026.12.3/homeassistant/components/opendisplay/manifest.json — HA dependency remains 8.3.1.

### v0.4.0 qualified storage implementation
- https://github.com/OpenDisplay/Firmware_Unified/blob/3.5.0/shared/protocol/opendisplay_protocol.h — sections 13–14, 0x0058 qualified discovery, fresh R/INITIALIZE expected state + options, WRITE_START EMPTY size-only 0x0070, guarded DISPLAY, source selection, 0x004C ACTION_INFO. Verify exact ACK and no auto retry.
- https://github.com/OpenDisplay/py-opendisplay/blob/v8.3.1/src/opendisplay/device/facade.py — `send_raw` uses secure channel and reentrant serialized transaction; raw replies unchecked by library. Adapter validates exact replies, owns transaction and connection on all uncertain outcomes.
- https://github.com/OpenDisplay/Firmware_Unified/blob/3.5.0/targets/nordic-zephyr/src/od_cmd_flash.c — qualified build links generic action runner; only actual ACTION_INFO and future qualification can establish capability. The absence of qualified ACTION bit does not prove no generic action runner. Do not change raw config until compatibility verified.
