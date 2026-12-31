# EN04: qualification before migrating to 3.5.0

Status: staged preflight, **NOT permission to install firmware**. Keep the known-working 3.4.0 system. This release adds read-only diagnostics and does not implement qualified storage mutations or autonomous button provisioning.

## Stage 1 — live evidence (3.4.0)

1. Stop slideshow and other automations that send images. Open Gallery or Recipes > Hardware & flash diagnostics > Read flash info / slots (diagnostic). Record the `migration` object. It contains no credentials, address or full config. Check native firmware/target/panel, `security_state`, `owner_session_open`, `ha_key_present`, and `transport_max_frame`. A reported budget >=86 is necessary, not proof of actual 3.5 compatibility.
2. Do not unclaim, reset, rotate a key or delete the native HA config entry. 3.5.0 removed legacy claim commands; even py-opendisplay 8.16.0 cannot enroll it via the new claim path. Already claimed devices retain the key but require a whole-value authentication handshake with ATT MTU >=89. Check the real path through ESPHome.
3. Make an HA backup including private Studio assets/configuration. Keep source images. The ten old slots were observed free, but re-read before updating; the on-device format changes. Do not initialize any store while diagnosing.

## Stage 2 — offline recovery assets and config backup

Official board target for the EN04 release is `xiao_nrf52840` (MCUboot release layout). Obtain both official releases from Firmware_Unified, not the legacy Firmware repo. For example, on konqi:

```sh
umask 077
mkdir -p "$HOME/downloads/opendisplay-recovery"
cd "$HOME/downloads/opendisplay-recovery"
for v in 3.4.0 3.5.0; do
  mkdir -p "$v"
  gh release download "$v" --repo OpenDisplay/Firmware_Unified --dir "$v" \
    --pattern 'opendisplay-xiao_nrf52840-ota.bin' \
    --pattern 'opendisplay-xiao_nrf52840-usb-2-install.zip' \
    --pattern 'manifest.json' --pattern 'SHA256SUMS' || break
  (cd "$v" && for f in manifest.json opendisplay-xiao_nrf52840-ota.bin opendisplay-xiao_nrf52840-usb-2-install.zip; do
    awk -v file="$f" '$2==file || $2=="*"file || $2=="./"file || $2=="*./"file {print $1"  "file}' SHA256SUMS > .verify-one
    test "$(wc -l < .verify-one)" -eq 1 && sha256sum --check .verify-one || exit 1
  done) || break
done
```

Inspect each manifest for the board and both artifact types; ensure all three downloaded files have matching checksum entries. This only downloads; it does not flash. Never use `usb-1-sd-erase.zip` for an already migrated 3.x device. USB step 2 alone as a recovery path from 3.x is documented but not hardware-verified in the upgrade guide; configuration retention is not guaranteed. Avoid claiming rollback has been proven on this actual unit.

For a direct BLE client on konqi, isolated from HA (not a replacement for HA's pinned dependency), py-opendisplay 8.16.0 CLI has `info --device OD...` and `backup-config --device OD... backup.json`. Use its existing local key store if already claimed; otherwise import the existing owner key privately using documented CLI instructions, **do not claim again**. Do not print or share backup.json, key files, or a full `info` report that might contain credentials. Verify the backup can be read locally. Do not run these commands while HA has an upload in progress. Do not run `update`, `migrate` or `setup` yet.

## Stage 3 — blockers before OTA

- Verify native client compatibility (current HA pins 8.3.1; even latest released 8.16.0 lacks new enrollment). Prefer upstream compatible client and HA version, not changing HA site-packages or overriding a pinned dependency.
- Verify exact board and bootloader layout, correct signed asset, backup, owner key, direct recovery access, and ability to run login with a single GATT write. Actual rollback on the unit still untested. Do not rely on reset or automatic rollback once a new image has been confirmed.
- Firmware 3.5.0 stores use a different format. The MCUboot release leaves old stores incompatible/unmounted, not automatically usable. Explicit initialization is destructive and remains unavailable in Studio. Keep images on HA and test with empty storage only after recovery gates are satisfied.
- Post-upgrade qualification: native HA login and configuration read; normal 6-colour test, then refresh timings/temperature, button events, colour24 live profile verification. Capture the new qualified inventory using the same read-only Studio diagnostic. Validate media identities and actual capabilities; do not infer availability of a second flash or local action runner from version alone.
- Qualified writes, navigation, fast stored playback, and partial updates are future implementation gates. No waveform changes.
