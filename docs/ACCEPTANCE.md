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

### v0.1.3 upload confirmation regression

Use the existing native six-colour baseline. Send once from Studio. While upload is in progress, interrupt only the browser's network briefly (do not stop HA or BLE) and reconnect without reloading the page. Verify the panel either confirms the original operation or explicitly reports unknown; no automatic second refresh. Compare physical display and Experiments history. Verify **Check last upload** retrieves the same receipt and that explicit dismissal does not transmit. Test normal upload, separate preview retrieval failure, genuine BLE failure and native cancellation. If the HA connection loss persists, gather Core logs and browser console/network errors with secrets removed; this release does not claim to fix the network itself. Re-run prior acceptance steps. Colour24 remains unsupported by the pinned encoder.

### v0.1.4 temperature and compressed-mode regression

Select a temperature entity for a real display, reload the panel/restart Core, confirm selection persists. Send Full with no explicit temperature; inspect recorded Celsius and entity ID. Change sensor state and send again; verify current value, then test unavailable sensor, manual override and °F conversion. Save calibration with valid temperature and verify metadata. Confirm offline preview still works without temperature, and no new upload occurs when sensor is invalid. With firmware that produces compressed drive modes, repeated discovery should not repeatedly decode identical packets; warnings from live sends or native integration may still occur. Full/Floyd–Steinberg remains functional; Colour24 rejects unavailable capabilities instead of guessing. Re-run all preceding tests.

## v0.1.5 — experimental Colour24 attempt
On the real 800×480 display with the cached mode list showing only full, load the benchmark photograph and choose Colour24. Preview should use raw mode/calibration or the unique 24-entry calibration candidate; if metadata is genuinely missing, record the precise error, do not force a guessed mode index. Send once, observe the physical display, count refreshes and save the result. Inspect the history for mode source/index, palette model, ambient and reported panel temperature. Confirm firmware refusal/substitution is not reported successful. Retest full Floyd–Steinberg, temperature sensor, reconnect receipt, presets and history. No reflash or manual heating.

## v0.1.6 — calibration range regression
Repeat Colour24 Render preview before Send to display. The old combined codes/lightness error must not occur. If palette construction fails, record the new message with palette model, mode index, flags and L* range. If preview succeeds, send once and observe the physical refresh; do not infer acceptance from the preview. Keep the prior Full reference, native integration, history, temperature source and receipt checks. No change to firmware.

## v0.1.7 — diagnostic capture
Confirm the panel header shows 0.1.7. Attempt Colour24 once, then Refresh devices, open Experiments and Inspect the newest failed or sent record. Verify `studio_version`, `colour24_library_runtime`, `colour24_live_config`, `colour24_cached_config` (if present). Copy the display-only diagnostic fields for offline reproduction. No need to retry if the same failure is recorded. Do not share source images or credential fields. Confirm routine state polling excludes raw snapshots, and repeat the Full baseline, receipt and temperature-source regression checks. This release does not claim successful Colour24 transmission.

## v0.1.8 — imported readback

Select the real panel and expand **Colour24 diagnostic profile**. Import `spectra6-panel35-fw340.json` only if it was captured from that very device (the test fixture corresponds to the original reported device; do not install it as a generic profile). Verify firmware 3.4.0, mode 9, 25–30 °C. Render Colour24 and confirm preview; no BLE required. Send once and inspect the experiment: `colour24_config_source` is `native` or `imported-readback`, `colour24_reread_config` appears if another read was needed. Check for physical three-pass refresh. If firmware substitutes mode 0, report panel temperature and stop; no 24-colour frames should be sent. Do not override firmware temperature policy. Remove or refresh imported profile after changing panel/firmware config. Repeat Full, temperature source, preset/history and upload-receipt regressions. Use a fresh direct readback for any other display.


### v0.1.9 additions (run in addition to all previous checks)

1. Back up HA and upgrade from a populated 0.1.8 installation. Verify private rollback file exists, every old experiment can be inspected/reused, source hash unchanged, previews display both legacy PNG/new JPEG thumbnails. Restart again, compare metadata and assets. Confirm bounded retention/dedup/GC and missing asset error without deletion of other records. Rollback uses original Store snapshot with old code, never new metadata.
2. Select native display without configuring any room sensor. Verify native temperature entity appears automatically (enable if disabled); compare ambient source separately, simulate unavailable native/room state and confirm ordinary full upload still works. Record device and firmware readings distinctly. Test calibration refusal without temperature, nearest matching palette with same sensor, no silent extrapolation, explicit palette still works.
3. Native baseline reference: render and send same small local dogs photo; compare against earlier native HA result. Re-render after configuration/palette change; if the frame hash differs, no image data should be sent until a new preview is made. Select file B after rendering A and verify old hash is invalidated. Exercise native cancellation, lost receipt, proxy disconnect, and post-send history failure; do not retransmit automatically. Use the ESPHome proxy that resolved SSD interference.
4. Compare four algorithms with same source once. Metrics are simulated, not colorimeter results. Test `adaptive_experimental` against unchanged baseline across different photos. Validate that large-image pre-resize does not visibly degrade quality; CROP remains 1:1. Benchmark on Pi using tools/benchmark_memory.py and actual HA RSS during full dither/DBS, record peak and 100-repeat resident growth. Synthetic decoder measurements alone are not end-to-end memory certification.
5. Send the six-ink chart and, only if firmware accepts Colour24, the 6×4 exact-index chart. Use controlled lighting and white balance; sample ordered centres and save. Check mismatch in firmware signature refuses custom 24 palette. Compare upstream and relative-D65 previews and physical results separately. Do not assume 27 °C sensor reading is the physical panel temperature. Confirm substitution still aborts before frame data.
6. Import exact native PNG from EPDOptimize external tool, compare physical output and simulated preview. Wrong sizes, transparency and non-native colors must fail, not be approximated. Test known ink pattern order. Actual library integration is not bundled.
7. Complete pinned-wheel CI and all prior acceptance tests before declaring stable.

## v0.2.0 — browser EPDOptimize (in addition to prior checks)
1. Update over the working v0.1.9, restart Core, hard refresh. Confirm Photos and all prior tabs remain functional before using EPDOptimize. No new history migration. Browser devtools should show only local module/asset URLs when the EPD engine is first loaded; the original compiled package hashes must match. Verify `blueNoise` loads the mask and renders without internet. Check HTTP and HTTPS as applicable.
2. Choose the benchmark dog photo, default Aitjcize/Balanced/Cover, render and compare with Floyd-Steinberg. Compare using identical crop/orientation, illumination, white balance and recorded device temperature. Send EPD once and the baseline once, photograph both. Change a setting/source/display, verify old EPD output cannot be sent. Verify no-device simulation, no send, correct error on invalid PNG. Test custom calibration, auto preset and another palette. Do not infer physical superiority from calibrated preview alone.
3. Inspect history: original photograph plus exact encoded PNG, frozen palette/settings, frame hash, temperature and confirmed status. Replay from history after fresh native PNG preview; preserve pixels and provenance. Delete old experiments and confirm shared references persist. Export device PNG and run existing native_png service. Confirm no change to proxy or Colour24 behavior. Simulate lost ACK and ensure no automatic retransmission.
4. Benchmark peak RSS on real HA and browser, separately. Run pinned-wheel and browser CI. Only declare physically validated after device tests.

## v0.2.1 — Colour24 EPDOptimize (in addition to all earlier tests)
1. Update over v0.2.0, Core restart, hard refresh; confirm all prior six-colour and native Colour24 paths, history, temperatures and proxy. Run unit, pinned wheel and browser CI jobs. No Store migration.
2. In EPDOptimize select Colour24 — firmware; render benchmark photo with Balanced/Floyd–Steinberg, same Cover fit as prior reference. Verify 24 appearance estimates and exact recipe token and hash. Compare all four paths and send each only with explicit user confirmation where required. Photograph with fixed lighting/exposure/white balance and record device and drive temperatures. Do not rank physical results by ΔE alone. Repeat with Lab, Chroma, Auto, Soft, Blue Noise; test optional edge/compression/local search separately before combinations. Confirm firmware refuses/substitutes outside policy without data transfer. Do not override firmware temperature.
3. Reopen exact saved recipe via Experiments, revalidate and replay; changing config, palette, token, PNG or hash must refuse. Editing settings restores original photo. Test selected measured calibration / nearest temperature, missing/duplicate palette and stale signature. No upload from offline or other panel. Do not send recipe markers via native PNG.
4. Send pure chart and use independent neutral reference with known RGB target and fixed exposure/illumination. Test one reference and per-patch references, review clipping and raw/corrected stored values. For mixtures, select eight pairs and render, inspect then explicitly send. Measure 24 patches in row-major order, compare predictions, save readings/notes manually; do not change production mapping based on unvalidated measurements.
5. Measure HA and browser RSS separately on 100 repeats, native vs EPD six and 24, local search on/off; measure full end-to-end including BLE and record device temperatures. Confirm unchanged memory/asset bounds and no native upload ownership regressions.

## v0.3.0 physical acceptance (not yet executed)
1. Confirm Photos and EPDOptimize still render/send six and 24 states as before, including rejection on firmware thermal substitution.
2. Create album, add two confirmed experiment images and a fresh baseline photo. Delete an inactive experiment; album remains independent. Show both pages. Previous/next wrap; center toggles slideshow. Map actual native button events, verify one action per press and no action on release. Restart HA; slideshow is paused. Test lost BLE connection: no automatic retry; state is unconfirmed.
3. Create short Portuguese Markdown recipe, long recipe, large-layout recipe, and structured JSON with scaling. Preview native 800×480; check all text and numbers; show, navigate, switch sections, exit to earlier album. Start existing HA timer; no per-second refresh. Test service calls without browser open.
4. Check read-only flash diagnostic on known firmware 3.4.0; capture raw replies (no erase or preload). Do not test HOLD/partial transmission: it is disabled. Compare physical 24-colour calibration chart against indices before claiming the brown/yellow issue solved.

### v0.3.1 empty collection regression
Open Gallery on a fresh page before creating any album. Verify Create album and No collections yet are visible, and Photos is still selectable. Repeat for Recipes before saving any recipe. Create an empty album; Preview must not appear until a page is selected and its preview successfully loaded. Switch tabs and confirm stale previews are not displayed. Simulate a failed or delayed pages_state response: within 8 seconds the error is displayed and navigation is usable. Retry after reconnecting. Existing stored albums and recipes must remain intact.

### v0.3.2 UI acceptance
- Verify Photos and EPDOptimize render/send beside previews; expand advanced settings, modify values and confirm preview invalidation as before.
- With empty gallery, create album, import several photos, verify sequential preparation and visible thumbnails. Start slideshow directly; confirm first page and then next/pause/physical buttons. Change interval/shuffle before start. Verify failed send does not arm playback.
- With >12 pages, browse batches and show correct absolute page index. Missing thumbnail must leave preview/show available.
- Save Markdown/JSON recipe, show from collection header, navigate with physical buttons, exit to previous gallery. Verify preserved two-column recipe display.
- Check dark/light HA themes and narrow mobile; only the navigation strip may scroll horizontally. Re-open advanced hardware controls and check diagnostic read-only behavior. Do not remove any earlier acceptance steps.

### v0.3.3 — HA-native actions and entities

1. Upgrade from 0.3.2 without removing the config entry; previous galleries,
   recipes and buttons remain intact. Inspect native OpenDisplay device for new
   Studio sensors (no duplicate native temperature/battery). Add another native
   device and confirm discovery; unload Studio without removing native entities.
2. Call render_recipe and render_text with show=false; no physical refresh;
   response ID can be passed to page_control open. Check text wraps across
   pages and keeps native colors; center returns to first page for documents.
3. Render camera.weather_wallpaper or local media with show=true. Check
   successful result, upload timestamp, mode, page count. Re-render same slot;
   collection count unchanged and preview not stale. No browser required.
4. Test failure and cancellation: original slot remains if commit fails; a
   failed send leaves saved collection and does not retry. Direct Studio upload
   invalidates managed confirmation, does not resume slideshow automatically.
5. Test Colour24 readiness inside/outside/unknown sensor window, without
   overriding firmware. Confirm no raw image payload in recorder/state.
6. Run HA contract CI, full unit suites and browser smoke; validate actual entity
   creation, actions and physical display on HA before claiming complete support.

### v0.3.4 typography
Prepare official assets with `python tools/prepare_fonts.py` before release; `REQUIRE_FONTS=1 python -m pytest -q tests/test_fonts.py` must pass. Compare both typefaces in normal and large layout, using Portuguese/Swedish accents, decomposed Unicode and `½ ¼ ¾ °C µg`. Verify page boundaries, contrast and absence of squares, then send both to the panel. Verify font selection is retained through the UI and action metadata. Existing stored pages must not change until explicitly regenerated. Run previous full regression suite.

Font provisioning regression: install fontTools in the build environment; confirm any reported Atkinson coverage gap is covered by DejaVu, verify mixed glyph baseline and line wrapping, run `REQUIRE_FONTS=1 python -m pytest -q`, commit `coverage.json` with the original assets.

### v0.3.5 recipe compact layout / latency
- Regenerate the exact recipe that formerly showed page 2/10, using both installed fonts. Check the original content, accented letters, heading styling, no leading column filler, and legibility at distance. Compare page count. Review long titles, long paragraphs and large mode; ensure footer clearance.
- Open recipe with fast disabled, navigate and record Last send timings (connection, prepare, upload+refresh, transfer callback/remaining). Compare against fast enabled; first page full, then next/previous, every fifth full. Inspect ghosting after each. Do not infer firmware mode solely from requested refresh. If unsatisfactory disable fast and resend. No automatic retries.
- Original photos and Colour24 must remain unchanged. Preserve font binaries from locally tagged v0.3.4 when applying the single v0.3.5 source commit.

### v0.3.6 named refresh and benchmark

1. Install over v0.3.5 with local font commit preserved (cherry-pick). Existing recipe renders, text/actions, gallery, EPDOptimize and Colour24 continue to work. No re-render needed for speed mode testing.
2. Open Recipes, select a recipe with two different pages. Open Refresh benchmark. Run one trial of full, then fast, full_quick, and temperature-appropriate faster mode. Each trial resets page 1 and tests page 2. Record Last send / benchmark row and photograph the physical screen after it stabilizes; compare readability and ghosting. Never approve a visibly poor or substituted mode. Try again only when device is idle and within its temperature window.
3. Test 15–24 / 25–30 / >30 °C and unknown sensor with mock config; check fallback / strict benchmark refusal. Verify accepted mode and reported firmware temperature. In normal navigation, apply Quick/Experimental/Auto to active session, then Next. First and every fifth turn remains full. Test legacy fast, photo and Colour24 regression. Auto must not pick any unapproved, refused, different-profile or out-of-window mode. Partial stays unavailable; no HOLD/RECT, no firmware writes.
4. Local unit tests, real Chromium with simulated backend, pinned real dependency CI contract. Actual firmware acceptance, elapsed time, power and ghosting require hardware. Do not declare the original performance target achieved without physical measurements.

### v0.3.7 physical acceptance
1. On same recipe at 25–30 °C, benchmark faster_warm. Confirm requested/accepted match, frame 192000 bytes and much smaller wire payload; compare against 143.072 s transfer regression and 16.486 s after callback. Full reset excluded from result. Repeat full_quick, fast and full; approve named mode only after optical inspection. Preserve actual benchmark record, no claim of <5s.
2. Hardware & flash diagnostics: read inventory only. Record mounted, free slots, stride, capacity and states. If unsupported or no space, stop; no mutation. With a short 2-page recipe and sufficient FREE slots, explicitly preload. Verify each CRC and no change on screen. Repeat same preload, verify reuse; interrupted writes may consume space, no automatic reclaim. Show one stored page; queue ACK is not optical confirmation. Wait for glass, record real elapsed time. Next in normal session still transmits; reopen regular session explicitly after stored page. No unattended repeated writes; no erase or flash action config.
3. Run all old tests/flows: gallery/slideshow, recipe pagination/Unicode, photos, Colour24 mode refusal, native upload lock, local fonts and HA contract. Partialcool stays disabled.

### v0.3.8 acceptance

1. On unchanged 3.4.0, rerun identical page benchmarks full, fast, faster_warm at eligible temperature. Record wire bytes, baseline bytes, START/data ACK/END/refresh-notification timing, observed refresh, mode/temperature. Never infer physical refresh solely from callbacks. Reject wrong mode/pass before any data; no retry. Old approvals not used by Auto.
2. Compare standard/compact/large recipes with actual official fonts, Portuguese and Swedish, ### headings and multi-column flow. Verify no truncation and mutually exclusive compact/large; actions preserve opt-in. Test current gallery, Photos, EPDOptimize, Colour24, flash read/preload and navigation without changes to firmware.
3. Before any firmware migration: validate native HA library auth compatibility and recovery, inspect qualified build and available stores without writes; back up as supported; do not change claim/key, format or adopt storage without explicit informed authorization. Physical navigation and refresh tests remain pending.

### Firmware migration qualification (0.3.9)
- On 3.4.0, old flash diagnostics must still list the physical ten slots; report also lists sanitized migration blockers. A claimed state without an authenticated session is not sufficient. No secret values in report.
- On 3.5.0 after independent safe migration, probe only with advertised protocol revision and live connection. Check actual store IDs, capability flags, geometry, slideshow cursor vs glass evidence. Reject truncated replies, mismatched IDs/cursors and unavailable extension. Never fallback to legacy mutation. Confirm no writes after errors. Local navigation or partial refresh not yet an acceptance claim.

### v0.4.0 qualified storage
Run physical gates in `docs/QUALIFIED_STORAGE.md` in order. Never initialize store 1. On unknown outcome, inspect before another explicit operation. Record action runner, actual slot geometry, CRCs, cursor/glass and full stored refresh duration. No claim of autonomous buttons, fast stored playback or partial updates until separately validated. Test legacy 3.4.0 read/preload/display and standard HA photo path remain available.
