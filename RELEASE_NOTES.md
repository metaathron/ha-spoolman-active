## v1.8.1

### Fixed

- Clearing the spool of an AFC lane works with the current AFC-Klipper-Add-On. It reported success, but the lane kept its spool.
- The webhook ID is no longer written to the log when a request from outside the local network is rejected.

## v1.8.0

### Breaking change

- Unless Home Assistant is set to Czech, the empty option of the spool dropdown is now called `None` instead of `Žádná`. Change it in automations that select it.

### Fixed

- Printers with AFC lanes: the sensors of the lanes no longer stop working after a restart, and lanes are no longer missing after a short outage during startup.
- A rejected API key is reported right at startup instead of endless retries.
- A printer that does not answer in time is reported properly, in Home Assistant and on the QR page.
- The spool dropdown shows the names of new spools instead of question marks, and an active spool that Spoolman does not know is no longer shown as none.
- The address of a printer can be changed in **Reconfigure**.
- Forms keep the entered values after an error.
- Entity IDs of buttons that you changed are no longer changed back after a restart.
- The `/spool/show/<id>` address stops working when the QR hub is disabled.
- Texts that were always in Czech follow the language of Home Assistant.

### Changed

- Home Assistant starts faster with many spools: QR codes are drawn when they are first shown, and files are no longer read in the event loop.
- The README explains who can see and use the webhook URL.

## v1.7.1

### Fixed

- **Security:** the `/spool/show/<id>` address of the QR hub ignored the *local only* option for requests through Home Assistant Cloud. Anyone who knew the webhook ID could change the active spool from the internet.

### Changed

- The API key field hides the key; the eye icon shows it.

### Development

- Tightened the permissions of the GitHub workflows, pinned the actions they use and added a security policy.
- Added linting and checks of the release package and translations.

## v1.7.0

### New

- QR-code entities now have a `url` attribute with the full address the code encodes (usable for copy/paste, NFC tags and automations).
- Reauthentication: if Moonraker starts rejecting the API key, Home Assistant offers to enter a new one instead of leaving the printer broken.
- Diagnostics can be downloaded from the integration's page (the API key and webhook ID are redacted).
- Ready for the Home Assistant Marketplace: brand images, integration category and connectivity in the manifest, automated tests, and releases published as a ZIP asset.

### Fixed

- Snapmaker U1 toolheads: if Moonraker was briefly unreachable while Home Assistant started, the `Tool <n>` devices were never created and their entities stayed unavailable until the next restart. Detection is now retried.
- Toolhead spool sensors of a toolhead with no Spoolman spool loaded are no longer left behind as "unavailable"; they show "unknown" until a spool is assigned.
- Toolhead detection now also considers Snapmaker's `filament_feed` objects, so a missing `extruderN` printer object can no longer drop a toolhead.
- Mirrored timestamp sensors (e.g. Spoolman's "registered") no longer fail when the Spoolman integration publishes a timestamp without a timezone.
- The first config-flow menu now passes its `step_id` (required by Home Assistant from 2027.5).

### Changed

- **Requires Home Assistant 2026.9 or newer.** Home Assistant 2026.8 changed how devices work (a device belongs to a single integration), and this release adopts the new API.
- The "Set active on <printer>" buttons and the QR-code images now appear directly on the Spoolman integration's own spool device again, instead of on a separate device of ours. They are removed together with the spool.
- Entities now use Home Assistant's standard naming with translated names and icons, so their *displayed* names change (for example the device name is prefixed). Entity IDs are unchanged.
- Internals modernised: `runtime_data`, `via_device_id`, `PARALLEL_UPDATES`, translatable error messages, descriptions for the setup fields.

### Upgrading

Update Home Assistant to 2026.9 or newer first. After the update, restart Home Assistant (or reload the integration): the old empty per-spool devices from earlier versions are removed automatically, and the buttons/QR codes move to the Spoolman spool devices. Dashboards and automations that use entity IDs keep working; ones that rely on the displayed entity names may need a look.

## v1.6.0

### New

- Snapmaker U1 toolhead support (read-only): real multi-toolhead printers exposing Snapmaker's own `print_task_config` object now get one `"<printer> - Tool <n>"` device per toolhead, each with the full per-attribute spool sensor set (same as the main "Aktivní cívka" sensors) plus a `binary_sensor` showing whether filament is actually fed through to that toolhead's nozzle right now. Single-toolhead printers are unaffected. There is currently no known way to *write* a spool assignment back per toolhead on Snapmaker's firmware, so this is visibility only - no select/button.

### Docs

- README clarifies that a stock Snapmaker U1 does **not** expose `AFC_lane`/`SET_SPOOL_ID` (despite earlier docs suggesting it might) and documents the new Tool N devices as the real, Snapmaker-specific mechanism.

### Upgrading

No action needed. If you have a multi-toolhead Snapmaker U1, reload the integration (or restart Home Assistant) to pick up the new `Tool <n>` devices.

## v1.5.0

### New

- The "Aktivní cívka" sensor (and each AFC lane's sensor) now carries *every* attribute Spoolman exposes for the active spool - weight, price, lot number, comment, dates, filament details, whatever it has - not just a fixed material/vendor/name/colour subset. Usable standalone without looking up the spool's own device.

### Fixed

- Devices could get a placeholder name (e.g. "? - ? - Cívka 18") right after a Home Assistant restart, only fixing itself after manually reloading the integration. This integration now waits for the Spoolman integration to finish loading first, so its entities' attributes are already populated by the time our devices get their names.
- Mirrored sensors with a timestamp/date device class (e.g. Spoolman's "registered" sensor) crashed every coordinator update with `'str' object has no attribute 'tzinfo'`. Mirrored values are now parsed into a real datetime/date object instead of copied as plain text.

### Upgrading

No action needed.

## v1.4.0

### New

- Optional Moonraker API key, for printers where Moonraker has "force_logins" (or no trusted clients) enabled and rejects unauthenticated requests. Set it on the printer's config/reconfigure screen; sent as an `X-Api-Key` header.
- Multi-extruder support: printers exposing Klipper "AFC_lane" objects (e.g. a 4-extruder Snapmaker U1 running the AFC-Lite stub or the full AFC-Klipper-Add-On) automatically get one full set of entities - dropdown, "set active"/"clear" buttons, sensor - per lane, plus a `&lane=` webhook parameter with a lane-picker step. Printers without AFC lanes are unaffected.

### Fixed

- Newly-added spool devices could show up unnamed under both "QR odkazy" and each printer's device list. Home Assistant 2026.8 stopped merging a device across multiple config entries; the per-spool "set active" button and QR code entities now get their own properly named device instead of silently relying on that merge.

### Known limitation

- AFC lane detection requires the printer's firmware to actually expose Klipper `AFC_lane <name>` objects and a `SET_SPOOL_ID` gcode macro. As of this release, stock Snapmaker U1 Extended Firmware does not expose either, even with "Spoolman Integration" enabled in Fluidd/Mainsail - lane entities simply won't appear until/unless the firmware adds it.

### Upgrading

No action needed. If you had spool devices showing up unnamed, reload this integration (or restart Home Assistant) - the fix applies automatically, but you may see an empty leftover "ghost" device for each previously-broken spool; safe to delete manually (Settings → Devices → open the empty one → Delete device).

## v1.3.0

### New

- The QR webhook page now automatically switches between a dark and a light look based on your phone/browser's own theme setting.
- Compatible with Spoolman's own label printing: stock Spoolman's built-in "print label as URL" feature, and the [Spoolman-NG](https://github.com/sherrmann/Spoolman-NG) fork, can generate codes that point straight at this integration (`.../spool/show/<spool_id>`) - see the README for setup.
- Each printer button on the picker page shows a live "offline" hint if that printer's Moonraker can't currently be reached (informational only - it doesn't stop you from trying).

### Fixed

- The webhook page's light theme had a dark patch behind the header that could make text hard to read.

### Docs

- README rewritten with a full parameter reference for both webhook URL shapes and a step-by-step guide to printing/writing labels (stock Spoolman, Spoolman-NG, NFC tags).

### Upgrading

No action needed - existing links and QR codes keep working exactly as before.

## v1.2.0

- New "QR links (webhook)" config entry: scan a spool's QR code to open a
  page and pick which printer to set it active on, localized (cs/en) and
  mobile-friendly. A separate QR code clears a printer's active spool, and
  a `printer=` link can apply either action directly for your own
  automations/NFC tags.
- Adds a QR-code image entity per spool, a "remove active spool" QR
  entity, and a diagnostic sensor with the webhook URL.
- Fixes material/vendor/name/colour lookup (used by this page and the
  printer's spool dropdown), which was reading entities that don't exist.
- README updated; version bumped to 1.2.0.

## v1.1.0

feat: add per-printer active spool device, sensors, select and clear …

## v1.0.0

Initial release
