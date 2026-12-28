# Hardware acceptance checklist

Run before marking release stable. Use one display, USB power, no concurrent browser connection, and disable automations that send native frames for the duration.

1. Install as custom integration, restart. Native display still connected; sidebar loads; select existing device. Remove/re-add Studio and verify no duplicate sidebar/service. Confirm non-admin cannot open RPC or directly call action.
2. Use original dogs photo and repeat native HA full/Floyd–Steinberg; record exact fit/rotation/tone and temperature. Studio baseline with identical parameters: preview, then send. Photograph under identical fixed lighting, exposure and camera position; compare. Any different result is a regression to investigate (not an automatic success). Repeat with original photo's orientation and transparent PNG.
3. Four algorithm previews should not refresh screen. Send one; compare physical result and preview. Verify single-pass exposure, tone and DBS individually; if installed API lacks a control, confirm explicit failure, no partial send. Save/load preset, restart and verify persistence.
4. Send six swatches. Sample colours in order, save named calibration. Render and send using that palette. Verify mapping black/white/yellow/red/blue/green, no swapped ink. Record ambient temperature and photo; repeat baseline to compare. Do not use the chart photo as absolute colorimetry.
5. At room temperature, test colour24 only after explicit choice. Record firmware refusal/substitution separately; verify no silent fallback. If it sends, confirm image and physical refresh cycles; do not claim independent confirmation of three passes from host alone. Compare grain, cyan, magenta, fur detail and contrast against native baseline. No overheating or waveform changes.
6. While Studio sends, another Studio request should report busy. Test native upload cancellation only in a controlled test; native may cancel Studio. Confirm no stale busy state. Unplug BLE device and test clear failure; reconnect and send. Test ESPHome proxy if available. Do not alter encryption keys.
7. Attach physical result photo and notes; restart; inspect history, reuse source and parameters, delete record. Verify history capped at 12 and not externally accessible. No real photos in repository. Try oversized/broken files and invalid settings.
8. Call action from automation with local media and saved preset. Confirm display and no double dither. After tests, leave native baseline available as rollback.

Report Core version, py-opendisplay version shown in panel, firmware version, exact settings and full HA error message (redact keys) on failure. The first hardware validation is outstanding.

### v0.1.1 preview regression
Select native device, load the local reference photo, select baseline, click Render preview. The image appears without BLE traffic; if processing fails, an actionable error appears beside the button. Compare four algorithms, including hyphenated names. Test all previously listed cases; do not treat preview success as a physical result. Verify 24-colour three-pass preparation and custom palette on actual HA before declaring supported.

### v0.1.2 discovery regression
1. With an already configured native device, open the panel after HA restart; a real display should be selected and baseline preset visible. Click Refresh devices. If no real device is listed, expand OpenDisplay discovery diagnostics and capture the reason or visible RPC error. Do not assume the native device is absent solely from a cropped screenshot.
2. Select the simulation-only profile, upload the same photo and render/compare six colours; preview must be 800×480 at rotation 0, without BLE traffic. File name remains shown after rendering. Send and physical calibration must be disabled and reject direct backend calls. Colour24/custom palettes require real device configuration; no silent approximation.
3. Test an initial failed discovery request followed by a file upload: discovery error must persist and refresh must recover. Test missing registry/cache or optional drive modes, then recovery. Explicit simulation selection remains on refresh; target changes invalidate preview. A stale nonempty device ID must fail on backend, not resolve to simulation. Verify real-device rendering and physical baseline send after selecting the real target, and rerun all prior checks.
