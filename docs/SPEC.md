# Persistent specification — independent of implementation

## Context and known physical evidence (2026-12-28)

- Seeed EN04, Spectra 6 7.3-inch 800×480, OpenDisplay 3.x installed and native HA connection works. LiPo 5000 mAh purchased; not yet installed when tests were reported. Room 21–23 °C. Do not mistake MCU temperature for panel temperature.
- Reference photo: two small dogs on saturated turquoise sofa with pink chevron cushion. Source supplied by user; kept out of public repository for privacy. Keep it as a local benchmark. Photo of six-colour native HA Floyd–Steinberg was judged reasonable/good, with visible stippling but natural detail. This is the preferred physical baseline, not a measured quantitative winner. Native action exact other settings were not recorded. Do not claim exact reproduction until recorded.
- Initial colour24 reduced grain but showed posterization, crushed shadows and warm shift. Later multi-parameter tuning reduced shadows but washed out image and increased orange cast. Neutral retest still warm with muted cyan. Lighting and camera angle differed. No controlled colorimetric comparison exists. 24 colours are experimental, not intrinsically superior; recommendation 25–30 °C, apartment 21–23 °C.
- Swatches showed insufficient cyan/magenta, many warm intermediate colours; camera RGB is not absolute colorimetry. Use stable illumination rather than requiring Swedish winter daylight. No new firmware/waveforms required for host experiments.

## Invariants

1. Keep native integration installed, owning discovery, authentication, sensors. No separate adapter setup, no key export, no dependency upgrade behind HA's back.
2. Native six-colour Floyd–Steinberg with neutral controls is reference. Never silently change the baseline or substitute another mode when requested mode fails.
3. Preview uses same preparation as transmission; send prepared frames, never pass already-dithered RGB to a second dither. No I/O for preview/compare. Live configuration read before encoding actual send.
4. No automatic claim of physical success before library returns. Error/cancel status distinct; physical state may be unknown after interruption. Never send firmware/config writes.
5. Every supported control is honoured or rejected explicitly. Experimental 24-colour mode uses firmware's frame mapping, three passes and existing palette; no arbitrary code ordering. Custom palette only correct fixed ink index order.
6. No credentials/photos in public repository/logs, no third-party network. Admin-only UI/RPC. Bounded input dimensions, bytes, persistent records. CPU work in executor; single processing slot. Respect native upload ownership and cancellation. Do not take a device from other integration by mutating its config.
7. Preserve experiment provenance (source hash, source, settings, palette RGB snapshot, library, studio version, room temp and physical assessment). Calibration temperature is metadata, not magic compensation. Distinguish preview from physical result. Regressions must be evaluated against all previous invariants, not only latest symptom.
8. Reinstall/reload must not register duplicate panels or expose stale service; unload must cancel owned tasks, not native ones. Core private interfaces are isolated, reviewed on upgrade.

## Planned, not shipped

- Integrate original EPDOptimize JS (license, pinned package, reproducible bundled frontend or server runtime, source map and reference tests), compare calibrated six-colour output against native Floyd–Steinberg. Confirm actual wire encoding without second dither.
- Calibration of 24-colour entries at room temperature with preservation of firmware pass code mapping. Correct camera white and illuminant, support instrument measurements; explicit temperature band selection.
- Adaptive presets only after actual multi-photo benchmark; benchmark cyan/magenta, shadow texture, skin/fur, neutrals, saturated colours, text and battery cost. Keep baseline through each iteration. Support reference images and quantitative perceptual scoring without assuming phone RGB is ground truth.
- More panels, media browser for sidebar, URL support with access restrictions, richer progress reporting, persistent preview-only experiment comparison, export/import lab records, full HA integration tests. Do not advertise planned items as shipped.

## Regression record: v0.1.0 preview (2026-12-28)

- User installed successfully; reported Render preview produces no visible result. No logs provided. Confirmed contract defect: Studio passed hyphenated dithering names to upstream `DitherMode`, whereas HA's pinned stack uses snake_case (e.g. `floyd_steinberg`). Keep persisted keys stable; translate only at adapter boundary. This defect is a likely explanation, not a confirmed on-device diagnosis.
- Upstream 8.3.1 lacks `prepare_drive_mode`, `show_prepared`, and the custom-palette keyword of main. Isolate compatibility paths by exact version, preserve actual frames and device mode indices, never redither or silently downgrade.
- Status/error must be visible beside operation controls, not solely above the fold. A successful response must contain actual image payloads. Validate all existing invariants and run real pinned wheel in CI.

## Regression record: v0.1.1 missing display / preview (2026-12-28)

- User's screenshot shows a loaded original photo and empty processed region; clicking Render preview yields `Error: Choose a display and image first.` Preset dropdown is also empty in the visible area. The screenshot is cropped below the top toolbar; it does not establish that the selector itself is missing. Confirmed frontend precondition unnecessarily requires a real device, and a failed initial state request can leave presets/devices empty and its error can be overwritten by a successful file operation. `display_modes=None` is another reproducible discovery failure in the old implementation; actual user-side cause remains unconfirmed.
- Offline rendering is independent of native discovery: a null/empty device ID denotes a clearly labeled 800×480 Spectra 6 six-colour simulation profile (panel 35, base rotation 0, approximately 128 ppi). Use the same single-pass pipeline; no BLE, history creation, real-device calibration or send. A nonempty stale/unknown ID must fail explicitly, not fall back. Offline profile is never used for physical writes. Do not invent 24-colour calibration/mapping. Selecting a different target invalidates previews/comparisons. Discovery errors and operation errors have separate state. Auto-select first real device if simulation was not explicitly chosen, preserve explicit simulation selection.
- Isolate optional metadata failures per native config entry and expose entry state / diagnostic reason. Missing registry/cache must not fabricate a device ID. Preserve all prior invariants, baseline, data storage and transmission ownership. Presets/history remain accessible when registry discovery fails. Add backend and frontend regression tests, plus pinned-wheel real offline-profile test to CI. Do not claim hardware validation from mocks.
- Additional upstream audit: pinned 8.3.1 `prepare_multipass` checks for BWRY16 (not Spectra 6 multi-pass). The existing experimental adapter must not silently downgrade; genuine colour24 support still requires a compatible encoder. This release does not change the multipass wire protocol or dependencies.
