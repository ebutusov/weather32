# Weather image server

Two independent parts that communicate through a directory:

- `generator.py` fetches the current weather and the 5 day / 3 hour forecast from the
  OpenWeatherMap 2.5 API, renders them into a 960x540 4bpp image (exactly 259200 bytes)
  and writes `image_YYYYmmdd_HHMMSS.bin` into the output directory (atomic write, old
  files pruned). If the download fails nothing is written, so the previous image stays.
  Needs Pillow.
- `server.py` serves the newest `image_*.bin` of that directory to the ESP32 e-paper
  client on every request, zlib-compressed (`Content-Encoding: deflate`, about 15 KB)
  when the client sends `Accept-Encoding: deflate`, raw otherwise. Standard library only.

```
python3 -m venv venv && . venv/bin/activate
pip install -r requirements.txt                        # generator only
cp config_template.json config.json                    # set appid and city
python generator.py --out-dir images                   # generate once
python generator.py --out-dir images --interval 600    # regenerate every 10 minutes
python generator.py --out-dir images --png             # also write preview PNGs
python server.py --dir images --port 8080              # GET http://HOST:8080/image (or /)
```

## Configuration

`config.json` (gitignored, it holds your API key; `--config PATH` for another location):

| Key | Meaning |
| --- | --- |
| `appid` | OpenWeatherMap API key (free account at https://openweathermap.org) |
| `city` | OpenWeatherMap city ID, e.g. `2643743`. Find it by searching your city on openweathermap.org: the ID is the number in the page URL |
| `units` | `metric` (°C, km/h) or `imperial` (°F, mph). Default `metric` |
| `lang` | API language, default `en`. The condition text uses the API's `main` field, which is always English |

Set `url` in the device `config.json` to `http://<server-ip>:8080/image`.

## Running as a service

The generator can also run from cron instead of `--interval` (it exits after one image).
OpenWeatherMap updates its data about every 10 minutes, so regenerating more often than
that is pointless; the free plan allows 60 calls a minute and each run makes two.
Options: `--keep N` (default 5) sets how many images stay.

A systemd unit pair works well, e.g. `ExecStart=/opt/weather32/venv/bin/python generator.py
--out-dir /var/lib/weather32 --interval 600` and
`ExecStart=/usr/bin/python3 server.py --dir /var/lib/weather32 --port 8080`, both with
`WorkingDirectory=` set to this directory.

## Testing without the API

`--save-json DIR` stores the API responses of a run; `--offline DIR` renders from them
without network or key (no `config.json` needed, units default to metric):

```
python generator.py --out-dir images --png --save-json sample
python generator.py --out-dir images --png --offline sample
```

## Layout

`render()` draws (text y in the code is the baseline):

- header: `City, CC @ 5/12/2026 19:21:50` (observation time in the city's time zone). The
  top-right corner (x > 760) is left empty: the device draws `[b: boot counter, r: reset
  reason]` there.
- left: current condition icon and the current temperature (as large as it fits; negative
  values get a narrower hand-drawn minus bar), then feels like with ▲ sunrise ▼ sunset, and a
  small table with pressure, humidity and wind
- right: today and the next four days (day, icon of the most frequent condition, high / low;
  today's range includes the current temperature)
- bottom strip: next five 3-hour forecast slots (time, temperature, icon, chance of
  precipitation and, when any is expected, its amount in mm)

Temperatures are shown as `−4°` (degree sign only, real minus sign) in either unit system.

Fonts and icons are bundled (`fonts/`, `icons/`), so the image is identical on every host.
Fonts: Open Sans Bold and Archivo Black, both under the SIL Open Font License
(`fonts/OFL-*.txt`).

## Format

Row-major, no padding, 2 pixels per byte. Per the driver (`epd_draw_pixel`), the LEFT
(even x) pixel is the LOW nibble, the right pixel the HIGH nibble. Nibble 0x0 = black,
0xF = white. `pack_4bpp()` does `(gray>>4) | (right_gray & 0xF0)`.
