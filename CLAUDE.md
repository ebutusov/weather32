# CLAUDE.md

This file provides guidance to Claude Code (claude.ai/code) when working with code in this repository.

## Project

Weather station for the LilyGO T5 4.7" e-paper S3 (ESP32-S3, 16MB flash, octal PSRAM) with **server-side rendering**. The firmware contains no weather logic: on each wake it downloads a ready-made 960x540 4bpp image (raw, exactly 259200 bytes; zlib-compressed on the wire, about 15 KB) over plain HTTP and shows it. The server in `server/` fetches OpenWeatherMap data and renders the image with Pillow (layout designed around a large current temperature readable from a distance). Firmware built with **ESP-IDF** (CMake, project `weather32_epd47`). Sister project of esp32cal (same firmware, calendar renderer).

## Code style
- Indent with tabs, never spaces. Tab width is 2. This applies to Python, HTML and JS too.
- Match this when writing or editing any file.
- Put the opening brace in the same line as if/while statement

## Build / flash

Requires an ESP-IDF environment (`IDF_PATH` set, e.g. via the ESP-IDF PowerShell/CMD shell; on this host `C:\Espressif\tools\Microsoft.v6.1.PowerShell_profile.ps1`). There are no tests or linter.

- `idf.py build`
- `idf.py -p COMx flash monitor` — flashes bootloader, partition table and app only. The SPIFFS image (built from `spiffs_image/` via `spiffs_create_partition_image` in the top-level [CMakeLists.txt](CMakeLists.txt), deliberately without `FLASH_IN_PROJECT`) is flashed separately with `idf.py -p COMx storage-flash`, which also overwrites `config.json`.
- Target/flash/PSRAM/console settings live in [sdkconfig.defaults](sdkconfig.defaults) (`sdkconfig` is generated and gitignored). After editing defaults, delete `sdkconfig` and re-run `idf.py set-target esp32s3` / build for them to take effect.
- Partition table: [partitions.csv](partitions.csv) — 4MB factory app, ~12MB `storage` SPIFFS, no OTA.

## Runtime configuration (SPIFFS)

Config is not compiled in. `/spiffs/config.json` (keys `ssid`, `password`, `url` (image server, required, plain `http://`), `sleep` in minutes; template in [html/config_template.json](html/config_template.json)) and the gzipped config web UI `index.html.gz` (source `html/index.html`, regenerate the `.gz` after edits — see [html/README.txt](html/README.txt)) are stored on the SPIFFS partition. The web UI talks to [main/mserver.cpp](main/mserver.cpp): GET `/config.json` to prefill, POST `/config` as multipart FormData with one field `data` holding the JSON (`sleep` as a number). `spiffs_image/` and `server/config.json` (holds the OpenWeatherMap API key) are gitignored — never print or commit their contents.

## Architecture

Single-shot, deep-sleep-driven flow in [main/app_main.cpp](main/app_main.cpp) (`app_main` runs once per wake; `g_boot_counter` in RTC memory survives sleep):

1. `display_init()` then read GPIO 21 (`XPIN_MAINTENANCE`, pulled up). **Low = maintenance mode**: start WiFi SoftAP `WEATHER32` (password `AP_PASS` hardcoded in app_main.cpp), mDNS as `MDNS_HOSTNAME`.local (`weather32.local`), mount SPIFFS, start the HTTP server ([main/mserver.cpp](main/mserver.cpp), serves the SPIFFS files / config UI and accepts config uploads), show the maintenance screen (`display_show_maintenance_info()`: AP name, password, `http://weather32.local` and the IP; values in the 56px font, so a longer `AP_PASS` than ~18 characters would not fit), and return (httpd task keeps running; no sleep; returning from `app_main` is fine in ESP-IDF). Every path that draws must call `epd_poweron()` first (and `epd_clear()` for a fresh screen) — without it the panel stays blank with no error.
2. Normal mode: mount SPIFFS → parse `config.json` (cJSON, `espressif/cjson` component) → connect WiFi STA ([main/net_wifi.cpp](main/net_wifi.cpp)) → `updateImage()` downloads the image from `url` straight into the framebuffer (`http_get_to_buffer` in [main/net_http_client.cpp](main/net_http_client.cpp); sends `Accept-Encoding: deflate` and inflates a `Content-Encoding: deflate` (zlib) response into the framebuffer, otherwise reads it raw; requires HTTP 200 and exactly 259200 bytes after inflating; `zlib` is in main's `REQUIRES`) → WiFi off → on success `display_draw_boot_info()` overlays `[b: <boot counter>, r: <reset reason>]` right-aligned at the top-right (baseline y=30; the server keeps that area empty); on failure the framebuffer is reset to white and an error text is drawn → power on EPD, clear, `display_update()` → `esp_deep_sleep_start()` for `sleep` minutes.
3. WiFi failure: draws an error (with poweron/clear/update) and `esp_restart()`s once; if the previous reset reason was already `ESP_RST_SW` it sleeps instead to avoid a reboot loop.

Key modules:
- [main/display_ui.cpp](main/display_ui.cpp) — PSRAM framebuffer (`g_framebuffer`, allocated in `display_init()`), exposed via `display_framebuffer()` / `display_framebuffer_size()` / `display_clear_framebuffer()`; only error, maintenance and boot-info text are drawn locally (zlib-compressed GFXfonts in `main/fonts/`: `opensans12b.h` (25px) from LilyGO's converter, `opensans36b.h` / `opensans56b.h` generated by [tools/fontconvert.py](tools/fontconvert.py) from `server/fonts/OpenSans-Bold.ttf` (Pillow; size in pixels; ASCII 0x20-0x7E by default), e.g. `python tools/fontconvert.py OpenSans56B 56 server/fonts/OpenSans-Bold.ttf > main/fonts/opensans56b.h`). Colored or white-on-black text goes through `textColored()` (`write_mode()` with `FontProperties`; the driver fills each glyph's whole box with `bg_color`, so bg must match what is underneath). Nothing reaches the panel until `display_update()`, so the panel must already be powered on.
- [server/](server/) — two independent Python parts sharing a directory (see [server/README.md](server/README.md)):
  - `generator.py` (Pillow only; OpenWeatherMap 2.5 `/weather` + `/forecast` via urllib, config in gitignored `server/config.json`: `appid`, `city` (city ID), `units` metric|imperial, `lang`). `parse_conditions()` / `parse_forecast()` turn API responses into display values (all times in the city's local time from OWM `timezone`, never the server's); `render()` draws the 960x540 landscape image: header, current conditions with icon and big temperature (left), today + next 4 days (right), strip of 5 three-hour slots with precipitation chance/amount (bottom); layout map in a comment above `draw_header()`. Text y is the baseline (anchors `ls`/`ms`/`rs`). `draw_big_temp()` fits and places the temperature by its ink (`ink_box()`: with the BASIC layout `font.getbbox()` returns the glyph cell, not the ink) and draws a negative sign as a narrow bar. Strip icons are the large artwork trimmed and scaled (`load_strip_icon()`). The header stays left of x=760 for the device's boot-info overlay. Writes `image_*.bin` atomically, prunes old ones, keeps the previous image on fetch failure. `--offline DIR` / `--save-json DIR` render from / save API responses for testing without a key.
  - `server.py` (stdlib only; serves the newest `image_*.bin` at `GET /image` (or `/`), zlib-compressed with `Content-Encoding: deflate` if the request's `Accept-Encoding` allows it (the newest image's compressed form is cached), 503 until one exists).
  - Bundled assets: `server/fonts/` (Open Sans Bold, Archivo Black; OFL) and `server/icons/` (150px large and 50px `sm_*` weather icons, opaque grayscale PNGs). Fonts use `ImageFont.Layout.BASIC` so renders are identical regardless of libraqm.
- Image format: row-major 4bpp, 2 pixels/byte, even-x (left) pixel in the LOW nibble, right pixel in the HIGH nibble; 0x0 = black, 0xF = white. Matches the driver's `epd_draw_pixel`, so the buffer is copied straight into the framebuffer.
- `components/epd_driver` — local copy of the LilyGO e-paper driver (I2S data bus, RMT pulses, ed047tc1 panel). `components/zlib` is vendored and required by the driver (compressed font glyphs); `mdns` and `cjson` come from the IDF component manager ([main/idf_component.yml](main/idf_component.yml)). New IDF dependencies must be added to `REQUIRES` in [main/CMakeLists.txt](main/CMakeLists.txt).

## Version control

Git repository, pushed to GitHub (remote `origin`, branch `master`). Ignored: build output (`build/`, `managed_components/`, `dependencies.lock`, generated `sdkconfig`), `spiffs_image/` (device config with WiFi credentials), `server/config.json` (API key), `server/images/` (generated images), Python caches/venvs, the local `.vscode` config files and `specs.md` (the original rewrite brief). Before committing, check that none of these or any real credential, API key or home network detail ends up staged.

## Editor

IntelliSense uses the Microsoft C/C++ extension (cpptools), not clangd — the `clangd.*` entries in `.vscode/settings.json` are inert (the tracked `.clangd` is only a flag filter). `.vscode/c_cpp_properties.json` points it at `build/compile_commands.json`, so run `idf.py build` first if includes show red squiggles. The `.vscode` config files are gitignored.

## Debugging

Uses the ESP-IDF VS Code extension with OpenOCD over the built-in USB-JTAG (`idf.openOcdConfigs` = `board/esp32s3-builtin.cfg`). If `.vscode/launch.json` is a generic `cppdbg` stub, delete it and run "ESP-IDF: Add VS Code Configuration Folder" to regenerate it. On Windows the JTAG interface needs the WinUSB driver (Zadig). USB drops in deep sleep, so debug in maintenance mode (GPIO 21 low) or break early in `app_main`.

## Gotchas

- Some `esp_wifi_*` calls (e.g. `esp_wifi_set_max_tx_power`) return `ESP_ERR_WIFI_NOT_STARTED` if called before `esp_wifi_start()`; with `ESP_ERROR_CHECK` this aborts at boot (see `wifi_connect_sta` in [main/net_wifi.cpp](main/net_wifi.cpp)).
- Main task stack is raised to 12KB in `sdkconfig.defaults` because WiFi + HTTP + JSON config parsing run on it (could likely be lowered now that weather parsing is gone; untested); lowering it caused a stack-overflow panic.
- Console is the built-in USB Serial/JTAG (`CONFIG_ESP_CONSOLE_USB_SERIAL_JTAG`), matching the board's `ARDUINO_USB_MODE=1`. The USB-OTG CDC console (`CONFIG_ESP_CONSOLE_USB_CDC`) does not enumerate until the app starts, so boot output is missed.
- The COM port disappears during deep sleep (USB is powered down) and re-enumerates on every wake, so `idf.py monitor` may need to be restarted or reconnect; the app only stays awake for a few seconds per cycle, except in maintenance mode (GPIO 21 low).
- `esp_http_client` is used without a certificate bundle, so the image `url` must be plain `http://` (the config page enforces this).
- `get_text_bounds()` in the driver takes the drawing origin `x`, `y` as *inputs* (pointers); initialize them.
