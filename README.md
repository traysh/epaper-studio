# ePaper Studio

A local, admin-only photo lab for Home Assistant's native OpenDisplay integration. Designed around the Seeed EN04 + 7.3-inch Spectra 6 (800×480) running OpenDisplay 3.x. Other devices are not hardware-tested. Version 0.2.1 is a **developer preview**.

## Install

1. Install Home Assistant 2026.12.3 or later and add your display via **Settings → Devices & services → OpenDisplay**. Confirm that `opendisplay.upload_image` works first.
2. Add this repository as a custom Integration repository in the Marketplace/HACS, install ePaper Studio, restart Home Assistant. Alternatively copy `custom_components/epaper_studio` into your HA configuration's `custom_components` directory and restart.
3. Go to Settings → Devices & services → Add integration → **ePaper Studio**. Click Submit. Open the **ePaper Studio** sidebar item as an administrator.
4. Select the existing display, choose a local JPEG/PNG/WebP (max 5 MiB / 25 megapixels), select a preset, render a preview, then send. Close the OpenDisplay web BLE connection first. No additional pairing or firmware installation.

The repository metadata initially assumes GitHub owner `traysh` and repo `epaper-studio`. Update manifest documentation, issue_tracker and codeowners if your repository differs. The Marketplace/HACS custom repository installation is the intended route; inclusion in its default catalogue is not claimed.

## Lab workflow

- **Photos:** baseline Floyd–Steinberg, ten upstream algorithms, four-way offline comparison, fit/rotation, exposure/saturation, single-pass shadows/highlights/tone/gamut/DBS, measured or ideal palette. Preview uses the upstream prepared frame, not a generic approximation. It is still a simulation, not a guarantee of reflected colour.
- **Calibration:** send a six-colour chart, photograph it straight-on with fixed white balance/exposure, click the six patches in the order shown (black, white, yellow, red, blue, green), edit the measured RGB values, name the palette and store temperature. Phone-derived RGB is approximate, not colorimetry. Use uniform illumination and a reference white; the tool does not automatically correct the camera or illuminant. Custom palettes are bound to the selected device and mode. Colour24 requires its own confirmed chart and matching firmware calibration signature.
- **Experiments:** up to 100 transmission attempts, bounded by 256 MiB of referenced binary assets; original bytes, original preview, processed preview, exact settings, palette snapshot, SHA-256, software versions, temperature, status, physical photograph and notes. Failed/cancelled attempts are not marked sent. Reuse an original and settings, save evaluations, delete records. Preview-only comparisons are not automatically persisted. Metadata is stored in private HA `.storage/epaper_studio`, with deduplicated binary assets in `.storage/epaper_studio_assets`, not in public `/local`. Backups may contain personal photos. Delete history before sharing backups. Uninstall retains storage for possible reinstall.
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
- A single-pass transmission uses `prepare_image` + `legacy.upload_prepared_image`; a multipass transmission uses `prepare_drive_mode` + `display.show_prepared` when available; the version-gated 8.3.1 adapter uses `prepare_multipass` + the same drive-write path as upstream `DisplayView.show`. The original legacy path requires firmware-advertised `colour24`; v0.1.5 adds an isolated Spectra bridge as described below. Multipass uses its own calibration and three passes. Outside the firmware temperature window it may shift colours or be rejected by firmware; no automatic fallback. The documented multipass API does not expose tone/gamut/DBS/shadows/highlights or custom palette. Those controls are disabled and validated server-side; the local Spectra bridge adds a separate 24-entry palette calibration path. No firmware or waveforms are modified.
- Integration shares HA's native OpenDisplay `runtime_data.upload_task` slot, a private Core contract. Studio refuses to start while native or Studio upload is active; a native upload may cancel Studio's task by design. External BLE clients are not covered. Do not trigger native and Studio uploads simultaneously. If Core changes its runtime contract, Studio fails closed. Authentication keys remain in the native entry and are not exposed to the UI.
- The original EPDOptimize 1.4.2 JavaScript engine is bundled locally as an independent browser processor. Native PNG import still accepts exact six-ink exports from external tools, without re-dithering. Experimental adaptive settings and simulated comparison scores are available; automatic camera/colorimeter correction, temperature interpolation and a validated automatic quality winner are not. No approximated algorithm is labelled EPDOptimize. See `docs/SPEC.md`.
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


### v0.1.9 — private assets, temperature, photo laboratory

**Upgrade:** back up Home Assistant before updating. The first startup migrates inline images/diagnostics to content-addressed files, preserving source bytes and metadata, and creates a private `.storage/epaper_studio.pre-v0.1.9` copy of the old Store if that file exists. Migration saves new metadata before collecting old references. This one-time migration can temporarily consume the old history's full RAM and additional disk space. Normal startup retains only metadata. The 256 MiB referenced-asset budget excludes the rollback backup and transient staging files; oldest experiments are evicted on subsequent writes when either the record or byte budget is exceeded. A failed migration does not intentionally delete old data. Keep both Store and asset directory in backups. Do not share the rollback backup: it includes private photos. For rollback to 0.1.8, stop HA, save the current Store/asset directory elsewhere, restore the pre-upgrade Store backup, install the old code and restart. Do not let old code operate on the new metadata format.

- **Temperature:** automatically finds the unique native OpenDisplay temperature entity through the device and config-entry registry, regardless of entity ID or language. Enable the native sensor in HA if disabled. Device electronics temperature, optional ambient sensor/manual reading, and firmware-reported drive temperature are separate. Missing sensors do not block normal sends. Calibration requires a known temperature. Older `temperature` and `temperature_entity` automation arguments remain supported. No fixed temperature correction and no waveform change. The firmware remains the authority for Colour24 acceptance/substitution.
- **Memory:** compressed source kept intact; JPEG draft decode and bounded intermediate long edge (2400 on panel 35), earlier resize before copying, original JPEG thumbnail at most 1000 pixels. Native 1:1 crop and prepared PNG paths retain exact pixels; PNG/WebP may still require full-resolution decoding. High-resolution inputs can produce different dithering than 0.1.8 due to earlier downsampling, not a byte-identical quality claim. One heavy operation at a time; cancellation holds ownership until the executor actually ends; one compare RPC, no repeated source upload per candidate. No cache of original image assets in RAM.
- **Comparison:** frame SHA-256 from preview must match live preparation if a preview was rendered before sending. The four algorithm candidates include simulated mean/P95 Delta E76 after Gaussian blur (2 pixels) and linear luma error; metrics are for aligned previews only, not a physical ranking or calibrated measurement. Keep the known-good native Floyd–Steinberg baseline. Replay restores a frozen custom-palette snapshot; if the old experiment lacks one it fails explicitly rather than guessing.
- **Calibrations:** six-colour chart and 24-colour chart (6 columns by 4 rows, row-major index). Sample the centre of each patch; only a confirmed Colour24 chart with matching firmware palette/pass-code signature can create a custom 24-colour palette. Keep exposure, white balance, lighting and panel temperature stable. Phone RGB samples remain approximate. Optional `@auto` selection chooses only a same-device, same-mode, same-sensor-origin palette within 3 °C. Otherwise it fails with a calibration instruction; default palette/normal upload is unaffected. No interpolation between unvalidated samples. `colour24_relative` tests Bradford adaptation of firmware media-relative Lab (D50 to D65), with no second white normalization; legacy model remains available by default. `adaptive_experimental` applies conservative deterministic tonal settings without overriding explicitly non-neutral controls; not a physically validated winner.
- **External EPDOptimize:** use the upstream [interactive tool](https://paperlesspaper.github.io/epdoptimize/) and export the *device colour* PNG at exactly 800×480 (not calibrated preview), then import it using the `native_png` preset. It rejects non-native colours, transparency, wrong dimensions and rotations; exact six ink indices are encoded once. The JavaScript package itself could not be fetched in the offline development environment and is not included. No second dithering; no network calls made by Studio. Original-library integration still pending.
- **BLE:** the user's prior failures were resolved with an ESPHome Bluetooth proxy after SSD interference on the Pi 5's internal Bluetooth. No new firmware, re-pairing, or native dependency replacement. Existing diagnostic readback fallback is preserved. Actual hardware and pinned wheel acceptance remain pending; see [performance measurements](docs/PERFORMANCE.md).

### v0.2.0 — original EPDOptimize 1.4.2

The **EPDOptimize** tab runs the exact ESM distribution supplied by the user, from the upstream 1.4.2 source commit recorded in `frontend/epdoptimize-1.4.2/UPSTREAM.txt`. The upstream assets, source maps, Apache-2.0 and bundled RgbQuant MIT notices are included. No CDN, runtime npm install, Node.js server or network image processing. The engine is lazy-loaded; the existing Photos tab and all HA service presets remain independent.

1. Select the real display (or the offline 800×480 profile). Open EPDOptimize, choose a local JPEG/PNG/WebP or use the existing Photos image.
2. Start with **Aitjcize / Balanced / preset dithering / Cover**. Choose calibrated alternatives, a named saved six-ink calibration, or the upstream auto recommender. Fit and rotate before dithering; only six physical colours are supported. The `auto` engine uses supported WASM paths with upstream fallback; JS may run on the browser main thread. The upstream 35-state tokens and Colour24 are not interchangeable with physical ink codes.
3. Click **Compare with Floyd-Steinberg** to render both from the same fitted source pixels (EPDOptimize colour estimate vs HA estimate, not physical measurements). Send either verified result; the native frame hash must still match live device configuration. No automatic resend.
4. For EPDOptimize, the browser calls upstream `ditherImage` and `replaceColors`, then verifies the calibrated-to-nominal pixel mapping. HA independently validates native PNG dimensions, opacity and exact six RGB codes and uses the existing `native-png` encoder. The record stores the original photo, exact device PNG, frozen settings/palette, version and actual frame hash in existing private bounded storage. History reuse restores the exact PNG; render it again to validate before replay. The original photograph is also available in the EPDOptimize tab. If a custom palette was used, select the appropriate current calibration manually for a new render; exact replay does not depend on that calibration still existing.
5. The browser-only engine is not an unattended service. Expand **Native ink codes and verified frame**, export the device PNG and place it in HA local media to use `epaper_studio.upload_image` with `preset: native_png`. The existing Python presets remain usable directly by automations. Neither HACS nor Home Assistant needs Node.js.

No new persistence migration or Bluetooth changes. EPDOptimize performs the expensive dithering in the browser; HA still decodes the nominal PNG and validates/encodes frames, and stores the original photo at send time. Actual RSS on the Pi and physical colour superiority are not yet measured. Browser smoke test is configured in CI; this development container blocks browser navigation, so local verification used Node CanvasLike and Python. Keep the known-working v0.1.9 tag as a fallback.

### v0.2.1 — EPDOptimize Colour24 (experimental)

The original EPDOptimize distribution remains byte-for-byte unchanged. Select **Colour24 — firmware** in EPDOptimize's palette menu for a real, unrotated panel 35 (800×480), or select a measured 24-state calibration / nearest-temperature calibration. The server obtains the selected device's validated live/cached or explicitly imported profile. The firmware D50 media-relative Lab estimates are Bradford-adapted to D65 and converted to sRGB (with gamut clipping); they are not independent measurements. A custom 24-colour palette must have distinct RGB appearances; duplicate appearances are rejected rather than ambiguously mapped.

- Start with Balanced (display luminance compression), preset dithering or Floyd–Steinberg. Try Lab and Chroma matching, Soft, Auto, and Blue Noise. Optional force-compression and edge-preservation controls use upstream options. Optional local search minimizes a bounded 2×2 linear-light surrogate objective; **not full DBS** and not necessarily a perceptual improvement. All experimental controls are opt-in. The original six-colour baseline is unchanged.
- Browser output contains **recipe markers** `#010000`…`#010017` (indices 0…23), **not physical ink codes**. HA validates exact opacity/size/markers, recomputes the calibration token from the selected profile and appearance palette, reconstructs the appearance and three frames from the device's existing calibration, and verifies the frame hash at send time. Never use a recipe PNG in a `native_png` automation or a generic Photos import. No changes to the established firmware START/temperature/substitution protection or BLE proxy. The saved recipe can be replayed via Experiments after a new successful validation, provided the same calibration still exists. No standalone automation for recipe PNGs is provided.
- **Compare all four paths** compares aligned fitted pixels: native six, original EPDOptimize six, OpenDisplay 24 and EPDOptimize 24, with simulated ΔE76, luma error, elapsed render/RPC time and PNG size. Each has its own verified frame and explicit send. When comparing a selected 24-colour palette, the six-colour EPDOptimize comparison uses Aitjcize; when comparing from six colours, the 24-colour paths use firmware default. This is not a measurement of real panel quality or per-render RSS.
- Calibration: optional measured neutral RGB reference (one global sample or one per patch) and known equal-channel neutral target, applied in linear light. Report clipping, retain raw samples and correction provenance. Use independent neutral references at matched exposure/lighting; no automatic illuminant estimation, camera profile, or colorimeter accuracy claim.
- **Mixture measurements** generates a 6×4 chart of eight ordered pairs and 25/50/75% coverage of the second recipe using exact 2×2 motifs. Send explicitly, photograph under controlled light, enter 24 measured RGB values and compare against linear-light RGB averages. It is a diagnostic only, never creates additional firmware states or changes production palette/mixing logic. Record pairs and results in experiment notes if desired; the diagnostic measurements themselves are not persisted automatically.

No new Store migration, firmware changes, or additional runtime dependency. The existing native paths and v0.2.0 tag are retained. The nine pinned-library tests and the actual-browser smoke test still require CI; test with real display before declaring physical quality or temperature behaviour verified.

## v0.3.0 — Gallery and Recipes (developer preview)

- Gallery: create album, import a baseline photo or add a confirmed experiment, show a page, then Play for slideshow. Previous/Next wrap around; Center pauses/resumes. No favorites. Page images are stored on HA, not the device. Albums remain after history removal. Limit 500 pages / 100 collections / 256 MiB, separate from history. Exact cached native PNG reused when possible; all saved photo frames checked against original hash. Some older experiments are reprocessed, not cached.
- Recipes: paste Markdown (`# Title`, `## Ingredients`, `## Instructions`; Portuguese equivalents), or JSON with `title`, `ingredients`, `steps`, optional `meta`, `language` (`pt`/`en`), `servings`, `target_servings`. To scale quantities, use ingredient objects `{"quantity":"1/2","unit":"cup","name":"sugar"}`. Save, preview, show. Short recipes show both columns; long recipes paginate, large reading layout optional. Center toggles sections when available; Exit restores the previous managed gallery if there was one. Timer control uses existing HA timer entities.
- Physical buttons: select the three native event entities in the page UI, save mapping. A press while another image is active is ignored. Slideshow never resumes unattended after reboot.
- HA actions: `epaper_studio.show_recipe` (device_id and markdown or recipe object, optional large); `epaper_studio.page_control` (device_id, action, collection for open, optional index/interval/shuffle/wait_seconds). Use action `open` then `play` to start slideshow. No browser required for these actions. Plain text must include section headings; URL import and voice intent integration not implemented.
- Hardware: read-only flash INFO/LIST diagnostic restricted to firmware 3.4.0, experimental; no writes to image slots, no autonomous on-device slideshow. Partial refresh planning is diagnostic only; all page writes are full refresh. Thermal wait on managed pages is optional, 0–300 seconds, advisory, firmware remains authoritative. No firmware or Bluetooth transport changes. The reported Colour24 brown→yellow discrepancy is not fixed.
- Validation: unit tests with mocked HA/transport; real HA, actual button events, physical refresh, and flash probe still require hardware acceptance. Back up HA before installation. Existing experiment history is unchanged; new private page store is independent.

## v0.3.1 — empty collection frontend regression fix
Fixes first opening Gallery or Recipes without any selected collection or preview, which could throw before fetching metadata and leave the panel busy. Read-only collection refresh now times out after 8 seconds with a retryable error. No storage migration, BLE transport or firmware changes. Regression reproduced against v0.3.0; 172 Python and 82 JavaScript tests passed locally, nine real-library tests skipped. Browser CI covers actual tab clicks; local Chromium navigation blocked by environment policy.

## v0.3.2 — Workspace redesign
- Responsive HA-themed layout; native/EPDOptimize side-by-side previews and processing controls; common render/send actions next to the preview. Advanced controls, diagnostic profiles and raw experiment metadata are expandable.
- Gallery and Recipes have a persistent collection selector, last-confirmed session panel, clear empty states, direct show/start actions, and bounded thumbnails. `page_control` now accepts `start` (gallery only), opening and starting the slideshow atomically only after the first page is confirmed. Multi-file import is sequential and never silently retried.
- Existing processing engines, private storage, recipe layout, buttons, thermal guards and BLE protocol are unchanged. No favorites, flash writes, storage migration or partial refresh.
- Browser UI test executes the actual custom element with a mock HA WebSocket, including two themes and desktop/mobile viewport checks. It is separate from the original EPDOptimize/browser integration test.

Validation for v0.3.2: 174 Python tests passed (9 real-library tests skipped), 84 JavaScript tests passed, and the real Chromium UI smoke test passed with mocked HA RPC. The separate HTTP-hosted EPD browser test remains blocked locally by `ERR_BLOCKED_BY_ADMINISTRATOR`; CI still runs it. No hardware validation claimed.

## v0.3.3 — Home Assistant entities and server render actions

Install/update through HACS and restart HA Core. Each loaded native OpenDisplay
receives Studio sensors and binary sensors on the **existing device**. A shared
coordinator samples cached state every five seconds; it does not open Bluetooth
connections or transfer images. Native battery, button and temperature entities
are not duplicated. Actual entity IDs are assigned by HA (and can be renamed).

| Entity | Meaning |
| --- | --- |
| Studio session | `idle`, `gallery`, `recipe`, `document` (managed session, not on-glass readback) |
| Studio collection | Collection title; `collection_id` attribute |
| Studio page / Studio page count | One-based page and number of pages |
| Studio upload progress | Percentage when transfer progress is reported; unknown otherwise |
| Studio last upload attempt / result | Timestamp and result of latest retained Studio upload record; result includes mode and history ID |
| Studio last render | Timestamp and ID/title/kind/page count of latest retained action-generated collection |
| Studio busy | Studio exclusive operation or native device upload observed in cache; sampling may miss very short operations |
| Studio slideshow active | Whether Studio intends to advance the current gallery |
| Studio page upload confirmed | Last managed upload succeeded; not proof of actual content on glass. Direct Studio upload invalidates it. Native/external uploads may not be observed. |
| Studio Colour24 temperature eligible | Advisory native device sensor inside the advertised window; unavailable without verified bounds or sensor. Firmware remains authoritative. |

New actions are registered at integration setup and accept an explicit native
OpenDisplay `device_id`. The render actions are admin-only (system automations
also work) and support optional JSON response data. `show` defaults to `false`:
rendering alone performs no display write. If `show: true`, the saved content is
opened after persistence. On a send failure the error contains the saved
collection ID; no automatic retransmission. All render actions use the existing
private bounded binary page library and enforce its 500-page, 100-collection and
256 MiB referenced-asset limits. No PNG or recipe body in the entity state or
response. `slot` is an optional 1–64 character name scoped to device and kind;
repeat renders atomically replace that action-owned collection, keeping its ID.
Rendering into an active slot pauses its slideshow and invalidates confirmation;
it does not change the glass until an explicit show. Manual gallery modifications
detach the slot, so a recurring action cannot erase manually added photographs.

```yaml
action: epaper_studio.render_recipe
data:
  device_id: YOUR_OPENDISPLAY_DEVICE_ID
  markdown: |
    # Doce de coco
    ## Ingredientes
    - 350 g coco fresco
    - 500 ml água
    - 200 g açúcar
    ## Modo de preparo
    1. Bata o coco com a água.
    2. Coe e cozinhe com o açúcar.
  slot: kitchen
  show: true
```

```yaml
action: epaper_studio.render_text
data:
  device_id: YOUR_OPENDISPLAY_DEVICE_ID
  title: Lista de compras
  text: |
    ## Frutas
    - Limões
    - Maçãs
    ## Outros
    - Farinha
  slot: shopping
  show: true
```

```yaml
action: epaper_studio.render_image
data:
  device_id: YOUR_OPENDISPLAY_DEVICE_ID
  camera_entity: camera.weather_wallpaper
  title: Weather wallpaper
  preset: baseline
  settings:
    fit: cover
  slot: weather
  show: true
```

Alternatively supply `image: {media_content_id: 'media-source://media_source/local/photo.jpg', media_content_type: 'image/jpeg'}` instead of `camera_entity`. Use only HA media sources and camera entities; no raw URL/path fetching. The snapshot is bounded to 5 MiB after acquisition. Server native presets, including `native_png` for already prepared nominal six-ink PNG, are supported; EPDOptimize rendering itself still needs a browser. When no exact native cache is available, the stored settings and palette snapshot are replayed and the frame hash must match before sending.

Use a response variable to prepare content without showing it and later display:

```yaml
- action: epaper_studio.render_text
  data:
    device_id: YOUR_OPENDISPLAY_DEVICE_ID
    text: 'Ready to cook'
    title: Kitchen
  response_variable: rendered
- action: epaper_studio.page_control
  data:
    device_id: YOUR_OPENDISPLAY_DEVICE_ID
    action: open
    collection: '{{ rendered.collection_id }}'
```

`epaper_studio.list_collections` is a response-only action (optional kind filter:
`gallery`, `recipe`, `document`). `upload_image`, `show_recipe` and `page_control`
remain backward compatible. Rendered text uses two columns or large reading
mode; it supports plain text, initial H1 and simple Markdown headings, not
arbitrary HTML or full Markdown. Text documents appear with recipes; the center
button returns to the first page. Existing recipe pagination stays unchanged.
The Home Assistant action contract test runs separately under Python 3.14 and
HA 2026.12.3 in CI. Physical testing remains necessary.

## v0.3.4 — typography and Unicode

Select **Typeface** in Recipes: Classic — DejaVu (default, compatible with prior layouts) or Atkinson Hyperlegible Next (medium body, bold labels, native 1-bit glyph rasterization). Serif headings are retained. For `render_recipe`, `render_text` and `show_recipe`, optionally set `font: atkinson` or `font: classic`. Existing cached pages must be regenerated to correct old missing glyphs. No runtime network downloads. No changes to images or BLE.

**Release preparation:** this source bundle does not contain font binaries. Before tagging a release, run `python tools/prepare_fonts.py` with Pillow and fontTools installed. This obtains the official DejaVu 2.37 archive (verified SHA-256) and Atkinson Hyperlegible Next at pinned upstream commit `7925f50f649b3813257faf2f4c0b381011f434f1`, verifies the fonts and copies their licenses. Run `REQUIRE_FONTS=1 python -m pytest -q tests/test_fonts.py`, then commit the generated `custom_components/epaper_studio/fonts/` directory and tag the release. All assets must be present in the release tree; no OS font installations required by HA. CI requires the real fonts; source-only local tests skip unavailable Atkinson tests. The original source bundle has intentionally no v0.3.4 release tag until assets are provisioned.

**Font provisioning regression:** If Atkinson lacks an expected glyph, provisioning now prints its Unicode code point and records coverage in `fonts/coverage.json`. DejaVu faces must still cover every required character. Atkinson uses DejaVu only for unsupported characters, aligned on a common baseline; wrapping and drawing use the same runs and widths. The fonts and coverage file must be committed together.

## v0.3.5 — compact recipes and page-turn diagnosis

Recreate existing recipes/documents to regenerate their cached PNG pages. Markdown headings are styled, paragraph gaps reduced, and column starts no longer contain spacer lines. The body font size and both typefaces are retained. The Recipes panel reports layout generation time and last send phase durations. Enable **Faster page turns (experimental)** before opening a recipe to request native FAST for subsequent navigation, with a full refresh on first open, every fifth page turn and resend. The live configuration and library must support compatible FAST; otherwise full refresh. Actual device behavior is not yet validated. No partial refresh or firmware changes. `epaper_studio.page_control` accepts `fast: true` when opening a recipe/document.

Apply this single source commit on top of the installed v0.3.4 release (which already contains the provisioned official fonts). Do not replace your font-assets commit with the source-only branch. Tag v0.3.5 after testing the merged tree with `REQUIRE_FONTS=1`.

### v0.3.6 — recipe refresh strategies and benchmark

In Recipes, select a multi-page recipe and open **Refresh benchmark**. Run one mode at a time; each trial shows page 1 with full refresh and measures the upload of page 2. Choose `full_quick` first; try `faster_warm` at 25–30°C or `faster_cool` at 15–24°C only when announced and accepted by the firmware. Inspect physical quality before clicking **Approve quality**. The first page and periodic refresh remain full. Named trials have a header-only START and uncompressed transfer; do not compare this transfer time directly with legacy compressed FAST. Auto uses approved successful results only. Partial is unavailable with the pinned transport.

Choose **Page refresh strategy** and click **Apply to active session**, or select it when opening a recipe. The HA `epaper_studio.page_control` action accepts `strategy: quality|fast|quick|experimental|auto|partial` on `open` or `action: strategy` for an active text session. `partial` falls back to full; it never sends HOLD codes. The previous `fast: true` option remains supported.

### v0.3.7 — compressed named refresh and experimental text-page storage
Named recipe modes now negotiate with a compressed header only, then send verified zlib bytes after mode/pass ACK; no automatic retry. Old uncompressed benchmark approvals are invalidated. Hardware & flash diagnostics supports read-only inventory, explicit **Preload recipe to device** (free slots only, no erase), and **Show stored page (experimental)** on verified nRF52840 firmware 3.4.0. Stored page display is full and queued, not completion-confirmed; wait for glass and reopen normal session for regular button navigation. Device-side autonomous navigation and partial refresh remain unavailable. Flash storage is optional and not used by Auto. See acceptance and performance docs.

### v0.3.9 — firmware migration preflight

The existing Hardware & flash diagnostics report now includes a sanitized live migration preflight. Firmware 3.5.0 on nRF52840 can be probed read-only using qualified store discovery when a connection can be established. This is not a full 3.5.0 compatibility release; no qualified store mutation, autonomous button setup or firmware update is enabled. Keep the existing firmware pending the gates in [docs/FIRMWARE_MIGRATION.md](docs/FIRMWARE_MIGRATION.md).

### v0.4.0 — experimental qualified storage on EN04 / 3.5.0
Read diagnostics, explicitly initialize the blank 4 MiB carrier (store 2), preload exact native pages and show a verified stored slot. Set/restore ordered slideshow source only for a complete exclusive collection. Module flash is untouched; no automatic erase or button provisioning. The screen still uses full refresh for stored ordinary frames. See [qualified storage validation](docs/QUALIFIED_STORAGE.md) before the first physical test. No new dependency or HA storage migration.
