# weather32

A low-power **weather station on a 4.7" e-paper display**, with server-side rendering.

The firmware runs on a [LilyGO T5 4.7" e-paper S3](https://github.com/Xinyuan-LilyGO/LilyGo-EPD47) (ESP32-S3) and contains no weather or drawing logic. Each time it wakes from deep sleep it downloads a finished 960×540 grayscale image from a small server on your network, shows it and goes back to sleep. Fetching the forecast from OpenWeatherMap and laying it out happens in Python on the server, so you can change the design without reflashing the device.

![Example image](docs/preview.png)

```
 OpenWeatherMap API                      your LAN
        │  (API key)
        ▼
 ┌──────────────┐  image_*.bin  ┌─────────────┐   GET /image   ┌──────────────────┐
 │ generator.py │ ────────────▶ │  server.py  │ ◀───────────── │ ESP32-S3 + EPD47 │
 │ (Pillow)     │   directory   │ (stdlib)    │   4bpp, zlib   │ wake → draw →    │
 └──────────────┘               └─────────────┘   ~15 KB       │ deep sleep       │
                                                               └──────────────────┘
```

## Features

- **Deep-sleep driven:** the device wakes, makes one HTTP request, refreshes the panel and sleeps for a configurable number of minutes.
- **Server-side rendering:** `generator.py` draws the current conditions with a large temperature, a 5-day forecast (today and the next four days) and a 3-hourly forecast with chance and amount of precipitation. Fonts and icons are bundled, so the image looks the same on any server.
- **No secrets in the firmware:** WiFi credentials, the server URL and the sleep interval live in `config.json` on the SPIFFS partition; the API key stays on the server.
- **Maintenance mode:** pull GPIO 21 low and the device starts its own WiFi access point with a configuration web page.
- **Error handling:** if the download fails or the image is invalid, the panel shows an error message. If WiFi fails, the device retries with one reboot and then sleeps instead of boot-looping. The boot counter and last reset reason are shown in the top-right corner.

## Repository layout

| Path | Contents |
| --- | --- |
| [main/](main/) | ESP-IDF application: wake flow, WiFi, HTTP client, maintenance web server, display |
| [components/epd_driver/](components/epd_driver/) | Local copy of the LilyGO ED047TC1 e-paper driver |
| [components/zlib/](components/zlib/) | Vendored zlib (used by the driver's compressed fonts) |
| [html/](html/) | Configuration web UI (`index.html` and its gzipped copy) and the `config.json` template |
| [server/](server/) | Python image generator and image server ([server/README.md](server/README.md)) |
| [docs/](docs/) | Preview image used in this README |
| [tools/](tools/) | `fontconvert.py`: TTF to e-paper driver font header (for the on-device maintenance and error screens) |
| [partitions.csv](partitions.csv) | 4 MB factory app and about 12 MB of SPIFFS storage, no OTA |

## Hardware

- LilyGO T5 4.7" e-paper **S3** (ESP32-S3, 16 MB flash, octal PSRAM, ED047TC1 960×540 panel)
- Optional: a jumper or switch from **GPIO 21** to GND to enter maintenance mode

## Getting started

### 1. Run the server

The server needs Linux (or any OS) with Python 3 and a free [OpenWeatherMap](https://openweathermap.org) API key.

```sh
cd server
python3 -m venv venv && . venv/bin/activate
pip install -r requirements.txt
cp config_template.json config.json      # set appid (API key) and city (city ID)

python generator.py --out-dir images --interval 600 &
python server.py --dir images --port 8080
```

`http://<server-ip>:8080/image` now returns the latest image. Add `--png` to the generator to also write preview PNGs. See [server/README.md](server/README.md) for the options and running it as a service.

### 2. Build and flash the firmware

This step needs [ESP-IDF](https://docs.espressif.com/projects/esp-idf/en/latest/esp32s3/get-started/) installed, with `IDF_PATH` set. The project is developed against v6.1. The `mdns` and `cjson` components are fetched automatically by the IDF component manager.

```sh
idf.py set-target esp32s3
idf.py build
idf.py -p COMx flash monitor
```

> **Change the maintenance access-point password** before flashing. It is hardcoded as `AP_PASS` in [main/app_main.cpp](main/app_main.cpp).

### 3. Configure the device

The device reads `/spiffs/config.json`:

```json
{
  "ssid": "your-wifi",
  "password": "your-wifi-password",
  "url": "http://192.168.1.10:8080/image",
  "sleep": 20
}
```

`sleep` is in minutes. The URL must be plain `http://`. There are two ways to load the configuration.

**Option A: flash the filesystem image.** Create a `spiffs_image/` directory (it is gitignored). Copy `config.json`, based on [html/config_template.json](html/config_template.json), and [html/index.html.gz](html/index.html.gz) into it. Then run:

```sh
idf.py -p COMx storage-flash
```

`storage-flash` replaces the whole SPIFFS partition, including any `config.json` already on the device.

**Option B: use maintenance mode.** Flash the filesystem image once so that the web UI is on the device. After that:

1. Hold GPIO 21 low while the device boots.
2. Join the `WEATHER32` WiFi network. The password and the address of the configuration page are shown on the panel.
3. Open `http://weather32.local` (or the IP address shown below it, e.g. on Android, which often does not resolve `.local` names) in a browser, enter your WiFi, image URL and update interval, and click **Save configuration**.
4. Release GPIO 21 and reset the device.

## Image format

The image is raw data with no header: exactly **259200 bytes** (960 × 540 / 2). On the wire it is
usually compressed: the device sends `Accept-Encoding: deflate` and the server answers with a zlib
stream (`Content-Encoding: deflate`, about 15 KB), which the firmware inflates straight into the
framebuffer. Clients that don't ask for it (e.g. `curl`) get the raw bytes.

- Row-major, 4 bits per pixel, 2 pixels per byte, no padding
- Left (even x) pixel in the **low** nibble, right pixel in the **high** nibble
- `0x0` = black, `0xF` = white

This is the e-paper driver's own framebuffer layout, so the firmware copies the bytes straight into its buffer. Any program that produces this format can drive the display.

## Debugging notes

- The console runs over the board's built-in USB Serial/JTAG. The USB port turns off during deep sleep, so `idf.py monitor` may need to reconnect after each wake.
- To debug with JTAG (OpenOCD, `board/esp32s3-builtin.cfg`), use maintenance mode, which keeps the device awake.

## Credits

- E-paper driver adapted from [Xinyuan-LilyGO/LilyGo-EPD47](https://github.com/Xinyuan-LilyGO/LilyGo-EPD47) (GPL-3.0)
- [zlib](https://zlib.net/) by Jean-loup Gailly and Mark Adler (zlib license)
- [Open Sans](https://github.com/googlefonts/opensans) and [Archivo Black](https://github.com/Omnibus-Type/ArchivoBlack) fonts, SIL Open Font License ([server/fonts/](server/fonts/))
- Weather data from [OpenWeatherMap](https://openweathermap.org)
