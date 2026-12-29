# ePaper Studio

A local, admin-only photo lab for Home Assistant's native OpenDisplay integration. Designed around the Seeed EN04 + 7.3-inch Spectra 6 (800×480) running OpenDisplay 3.x. Other devices are not hardware-tested. Version 0.1.4 is a **developer preview**.

## Install

1. Install Home Assistant 2026.12.3 or later and add your display via **Settings → Devices & services → OpenDisplay**. Confirm that `opendisplay.upload_image` works first.
2. Add this repository as a custom Integration repository in the Marketplace/HACS, install ePaper Studio, restart Home Assistant. Alternatively copy `custom_components/epaper_studio` into your HA configuration's `custom_components` directory and restart.
3. Go to Settings → Devices & services → Add integration → **ePaper Studio**. Click Submit. Open the **ePaper Studio** sidebar item as an administrator.
4. Select the existing display, choose a local JPEG/PNG/WebP (max 5 MiB / 25 megapixels), select a preset, render a preview, then send. Close the OpenDisplay web BLE connection first. No additional pairing or firmware installation.

The repository metadata initially assumes GitHub owner `traysh` and repo `epaper-studio`. Update manifest documentation, issue_tracker and codeowners if your repository differs. The Marketplace/HACS custom repository installation is the intended route; inclusion in its default catalogue is not claimed.

## Lab workflow

- **Photos:** baseline Floyd–Steinberg, ten upstream algorithms, four-way offline comparison, fit/rotation, exposure/saturation, single-pass shadows/highlights/tone/gamut/DBS, measured or ideal palette. Preview uses the upstream prepared frame, not a generic approximation. It is still a simulation, not a guarantee of reflected colour.
- **Calibration:** send a six-colour chart, photograph it straight-on with fixed white balance/exposure, click the six patches in the order shown (black, white, yellow, red, blue, green), edit the measured RGB values, name the palette and store temperature. Phone-derived RGB is approximate, not colorimetry. Use uniform illumination and a reference white; the tool does not automatically correct the camera or illuminant. Custom palette is bound to the selected device and used in single-pass Spectra 6 only.
- **Experiments:** last 12 transmission attempts; original bytes, original preview, processed preview, exact settings, palette snapshot, SHA-256, software versions, temperature, status, physical photograph and notes. Failed/cancelled attempts are not marked sent. Reuse an original and settings, save evaluations, delete records. Preview-only comparisons are not automatically persisted. The bounded history is stored in private HA `.storage/epaper_studio`, not in public `/local`. Backups may contain personal photos. Delete history before sharing backups. Uninstall retains storage for possible reinstall.
- **Presets:** baseline, photo (experimental single-pass adjustments), colour24 (experimental), dashboard, plus custom settings. None besides the native baseline has been validated on this particular physical panel. Presets are explicit; no unvalidated automatic quality ranking.

## Automation

```yaml
action: epaper_studio.upload_image
data:
  device_id: YOUR_NATIVE_OPENDISPLAY_DEVICE_ID
  image:
    media_content_id: media-source://media_source/local/photo.jpg
    media_content_type: image/jpeg
  preset: baseline
  settings:
    fit: cover
  temperature: 22
```

Use the HA action editor to select a device and local media. The action accepts local media sources and uploaded media objects supported by HA, not arbitrary remote URLs. The service uses the same pipeline as the lab. Only administrators may call it directly; trusted system automations can call it without a user context.

## Compatibility and limitations

- Reuses the native integration's installed `py-opendisplay` rather than pinning a second, potentially incompatible library. Core 2026.12.3 pins 8.3.1. Source contracts were checked against Core 2026.12.3 and the upstream library's current documentation/source; the exact 8.3.1 wheel was not available in the development sandbox. Features check for the required API and raise clear errors rather than silently dropping controls or re-dithering a preview. This is a hardware validation candidate, not an end-to-end certified release.
- A single-pass transmission uses `prepare_image` + `legacy.upload_prepared_image`; a multipass transmission uses `prepare_drive_mode` + `display.show_prepared` when available; the version-gated 8.3.1 adapter uses `prepare_multipass` + the same drive-write path as upstream `DisplayView.show`. The original legacy path requires firmware-advertised `colour24`; v0.1.5 adds an isolated Spectra bridge as described below. Multipass uses its own calibration and three passes. At 21–23 °C it may shift colours or be rejected by firmware; no automatic fallback. The documented multipass API does not expose tone/gamut/DBS/shadows/highlights or custom palette. Those controls are disabled and validated server-side. No firmware or waveforms are modified.
- Integration shares HA's native OpenDisplay `runtime_data.upload_task` slot, a private Core contract. Studio refuses to start while native or Studio upload is active; a native upload may cancel Studio's task by design. External BLE clients are not covered. Do not trigger native and Studio uploads simultaneously. If Core changes its runtime contract, Studio fails closed. Authentication keys remain in the native entry and are not exposed to the UI.
- EPDOptimize is a JS library, not Python. Its actual engine, adaptive automatic presets, fully automated 24-colour calibration, spectrophotometer support, URL browser, and advanced quantitative scoring are **not implemented in 0.1.0**. See `docs/SPEC.md`. No approximated algorithm is labelled EPDOptimize.
- First installation and hardware testing must be performed on the user's actual HA. Local tests use doubles for the upstream library, not a real BLE device.

## Development

```sh
python -m pip install pillow pytest numpy
python -m pytest -q
python -m compileall -q custom_components
node --check custom_components/epaper_studio/frontend/panel.js
```

See [specification and regression checklist](docs/SPEC.md), [physical acceptance tests](docs/ACCEPTANCE.md), and [upstream references](docs/UPSTREAM.md).

### v0.1.1 regression fix
- UI preset/setting keys remain hyphenated for existing records, but the upstream enum requires snake_case.
- Errors are now displayed near Render preview/Send, and invalid empty responses are rejected.
- Added explicit 8.3.1 preparation and send adapters; real-wheel contract checks in CI. Local offline tests do not substitute for actual HA/BLE validation.

### v0.1.2 discovery and offline preview

- The Display selector always includes a preview-only Spectra 6 7.3-inch profile (800×480, six native colours, panel 35, rotation 0). Preview and Compare can run with no loaded native device. This is a simulation, not a reading from the physical display. Select a real device for its cached configuration, device calibration or multipass mode. Sending and calibration remain unavailable in simulation; the backend rejects them too.
- Device discovery tolerates absent optional drive-mode metadata, reports missing cache/registry records and entry state, and isolates metadata failures instead of hiding presets and all devices. A discovery RPC failure remains visible after loading a photo. Refresh devices retries discovery, selects the first available real device by default, and preserves an explicitly chosen simulation profile. A changed target invalidates the old preview.
- File selection survives the UI rebuild; the retained filename is shown even if the native file chooser resets. Existing settings, BLE ownership, storage and baseline are unchanged.
- If a real device is missing, expand **OpenDisplay discovery diagnostics** at the top and report the entry state/reason (or the discovery RPC error). Also check Home Assistant logs. No new firmware or re-pairing is required.
- The exact cause of the reported missing-device selection on the user's HA is not yet confirmed. Offline preview does not fix a failed server RPC, and is restricted to the six-colour profile. The 8.3.1 multipass encoder rejects schemes other than BWRY16; Spectra 6 Colour24 requires a compatible newer encoder before it can be considered supported. No fallback to six colours on an explicit multipass request.

### v0.1.3 upload confirmation

Photo sends from the sidebar use a short acknowledgement and a separate, bounded server-side receipt. A lost WebSocket response is not a failed BLE write. The browser polls by request ID and never automatically retransmits. If confirmation is unavailable, inspect the display or choose **Check last upload**; dismiss an unknown upload only after checking. Receipts are kept in memory (last 32, no active eviction), not across HA restart/reload, while experiment history remains persistent. Preview/history retrieval errors are separate from acknowledged upload success. Calibration swatches and the automation service retain their previous synchronous contracts. This release does not add the missing Spectra 6 colour24 encoder.

### v0.1.4 temperature source and drive-mode diagnostics

Select a real display, then choose **Room temperature source** from Home Assistant's temperature sensor entities. The source is saved per device and reused by the sidebar, chart, calibration and automation action. Manual temperature is optional for sending and required for calibration if no source is configured. The backend reads the sensor at operation time, converts °F/K to °C, records the source entity and numeric Celsius value, and rejects unavailable/invalid readings rather than assuming 22 °C. Calibration metadata is captured when the palette is saved; keep conditions stable while drawing and measuring the chart. The ambient sensor is metadata, not a way to override the firmware's internal panel temperature or waveforms. The `upload_image` service supports `temperature_entity` as a per-call override, or explicit `temperature` as a manual override; don't supply both. Existing storage is retained.

The reported 0xae parse warning (need 32927 bytes) is consistent with the 8.3.1 parser treating `seq_len` bit 15 (compressed sequence) as a length; 32927 - 37 = 0x807a. Cache identical drive-mode metadata for discovery only, reducing repeated parser warnings from Studio polling. Never alter firmware or globally suppress logs. Actual transmission still validates live modes. This release does not add the missing 24-colour encoder or repair the native parser; the web Toolbox remains the alternative.

### v0.1.5 — experimental Colour24 without advertised-mode gate

The native parser's list of modes is no longer a prerequisite to send. On 8.3.1, Studio can use its local 800×480 Spectra bridge to recover named mode metadata and three-bit, 24-entry calibration from the raw packets. If the named mode is absent, a unique compatible calibration with an unclaimed nonzero index can be used as an experimental candidate. A header-only START allows firmware to confirm the index and three passes before any frame data is transmitted. Firmware rejection/substitution remains an error; no blind mode index, palette fabrication or automatic fallback. If required calibration is unavailable, the attempt stops with a specific error. Preview and actual send use the same encoder. Three-pass output is experimental; legacy absolute-Lab approximation (if required) is recorded in experiment metadata. The old native dependency remains untouched. Physical verification is still required. The v0.1.4 temperature entity and all previous features remain unchanged.

### v0.1.6 — Colour24 calibration range
Accept the full packed uint16 codes and signed media-relative Lab values described by the protocol, including colours lighter than the stock paper white. Keep three-pass extraction, structural validation, explicit firmware acceptance and no fallback. More specific diagnostics if palette construction fails. Hardware validation pending.

### v0.1.7 — diagnostic capture for Colour24 routing

A Colour24 attempt now records bounded, display-only mode and calibration packets and live versus native cached display metadata, even on preparation failure. Inspect the attempt in Experiments after Refresh devices. No change to firmware, encoder or native dependencies. The aim is to reproduce the actual configuration rather than guess another correction.

### v0.1.8 — Colour24 readback fallback

If native HA config is incomplete, expand **Colour24 diagnostic profile** for the selected real device and import the diagnostic JSON obtained by directly reading that device with py-opendisplay 8.16.0. Import is explicit, per-device and removable; it is not a generic palette, and the fixture is not automatically applied. The sender retries the live read, prefers valid current config, and verifies the imported profile against the live panel and firmware release when needed. The firmware must still acknowledge the requested index and pass count before frames are sent. The captured mode permits 25–30 °C and can be substituted by firmware; the room sensor is not the panel temperature. Full is unchanged. The capture is retained as a regression fixture, and physical Colour24 success remains to be demonstrated.
