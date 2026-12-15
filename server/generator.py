#!/usr/bin/env python3
"""Renders an OpenWeatherMap forecast as a 960x540 4bpp e-paper image.

Current conditions and the 5 day / 3 hour forecast are read from the
OpenWeatherMap 2.5 API (free tier, needs an API key). Each run writes a new
file image_YYYYmmdd_HHMMSS.bin (atomically) and prunes old ones. The web
server (server.py) always serves the newest file. If the weather cannot be
fetched, nothing is written and the previous image stays.

Layout: current conditions on the left (icon, large temperature, condition,
feels-like, sunrise/sunset, pressure, humidity, wind), daily forecasts for
today and the next three days on the right, and a bottom strip with the next
five 3-hour forecast slots. All times are shown in the city's local time
(OpenWeatherMap "timezone" offset), not the server's.

Third-party dependency: Pillow.
"""
import argparse
import datetime
import glob
import json
import os
import sys
import time
import urllib.parse
import urllib.request

from PIL import Image, ImageDraw, ImageFont

WIDTH = 960
HEIGHT = 540
IMAGE_SIZE = WIDTH * HEIGHT // 2  # 259200
API = "http://api.openweathermap.org/data/2.5/"
PREFIX = "image_"
SUFFIX = ".bin"

BASE_DIR = os.path.dirname(os.path.abspath(__file__))
FONT_DIR = os.path.join(BASE_DIR, "fonts")
ICON_DIR = os.path.join(BASE_DIR, "icons")

# Bundled fonts (OFL, see fonts/OFL-*.txt) so rendering is identical on every platform
TEXT_FONT = "OpenSans-Bold.ttf"
BIG_FONT = "ArchivoBlack-Regular.ttf"

BLACK = 0x00
GRAY = 0x66   # secondary text
LIGHT = 0x55  # separator lines (lighter ones fade on the panel)

MINUS = "−"
DEGREE = "°"
WEEKDAYS = ["Mon", "Tue", "Wed", "Thu", "Fri", "Sat", "Sun"]  # datetime.weekday() order

HOURLY_COUNT = 5  # 3-hour slots in the bottom strip
DAILY_COUNT = 5   # days on the right, starting today

# Unit labels per OpenWeatherMap "units" value. Wind speed is m/s in metric
# (converted to km/h here) and mph in imperial.
UNITS = {
	"metric": {"temp": "C", "wind": "km/h", "wind_factor": 3.6},
	"imperial": {"temp": "F", "wind": "mph", "wind_factor": 1.0},
}

# The device draws "[b: <boot counter>, r: <reset reason>]" right-aligned at the
# top-right corner (baseline y=30, about 150px wide): keep the header text left of this.
HEADER_MAX_X = 760

_font_cache = {}
_icon_cache = {}


def load_font(name, size):
	key = (name, size)
	if key not in _font_cache:
		# BASIC layout: same result whether or not Pillow was built with libraqm
		_font_cache[key] = ImageFont.truetype(os.path.join(FONT_DIR, name), size, layout_engine=ImageFont.Layout.BASIC)
	return _font_cache[key]


def load_icon(name):
	"""Icon from icons/ as a mode "L" image (unknown names fall back to dummy)."""
	if name not in _icon_cache:
		path = os.path.join(ICON_DIR, name + ".png")
		if not os.path.exists(path):
			path = os.path.join(ICON_DIR, "dummy.png")
		_icon_cache[name] = Image.open(path).convert("L")
	return _icon_cache[name]


def load_strip_icon(name, box):
	"""Large icon artwork trimmed to its drawn part and scaled to fit box (w, h)."""
	key = (name, box)
	if key not in _icon_cache:
		im = load_icon(name)
		bbox = im.point(lambda p: 255 if p < 200 else 0).getbbox()
		if bbox:
			im = im.crop(bbox)
		k = min(box[0] / im.width, box[1] / im.height)
		_icon_cache[key] = im.resize((max(1, round(im.width * k)), max(1, round(im.height * k))), Image.Resampling.LANCZOS)
	return _icon_cache[key]


def load_config(path):
	with open(path, encoding="utf-8") as f:
		cfg = json.load(f)
	if not cfg.get("appid"):
		raise ValueError("%s: 'appid' (OpenWeatherMap API key) is required" % path)
	if not cfg.get("city"):
		raise ValueError("%s: 'city' (OpenWeatherMap city ID) is required" % path)
	cfg["city"] = str(cfg["city"])
	cfg.setdefault("units", "metric")
	cfg.setdefault("lang", "en")
	if cfg["units"] not in UNITS:
		raise ValueError("%s: 'units' must be one of %s" % (path, ", ".join(UNITS)))
	return cfg


# -- data --------------------------------------------------------------------

def api_get(endpoint, cfg):
	query = urllib.parse.urlencode({"id": cfg["city"], "units": cfg["units"], "lang": cfg["lang"], "appid": cfg["appid"]})
	req = urllib.request.Request(API + endpoint + "?" + query, headers={"User-Agent": "weather32-generator"})
	with urllib.request.urlopen(req, timeout=20) as r:
		return json.load(r)


def fetch(cfg):
	"""Return (weather, forecast) API responses as dicts."""
	return api_get("weather", cfg), api_get("forecast", cfg)


def load_offline(directory):
	"""Read weather.json and forecast.json saved earlier (see --save-json)."""
	with open(os.path.join(directory, "weather.json"), encoding="utf-8") as f:
		weather = json.load(f)
	with open(os.path.join(directory, "forecast.json"), encoding="utf-8") as f:
		forecast = json.load(f)
	return weather, forecast


def local_time(unix, offset):
	"""Unix timestamp -> datetime in the city's time zone (fixed UTC offset in seconds)."""
	return datetime.datetime.fromtimestamp(unix, datetime.timezone(datetime.timedelta(seconds=offset)))


def degree2wind(deg):
	if deg < 10 or deg >= 350:
		return "N"
	if deg < 80:
		return "NE"
	if deg < 100:
		return "E"
	if deg < 170:
		return "SE"
	if deg < 190:
		return "S"
	if deg < 260:
		return "SW"
	if deg < 280:
		return "W"
	return "NW"


def fmt_int(v):
	return "N/A" if v is None else str(int(round(v)))


def fmt_temp(v):
	"""Rounded temperature with a real minus sign and a degree sign, e.g. "−4°"."""
	if v is None:
		return "N/A"
	n = int(round(v))
	return (MINUS + str(-n) if n < 0 else str(n)) + DEGREE


def parse_conditions(w, units):
	"""Current conditions from the /weather response."""
	tz = w.get("timezone", 0)
	main = w.get("main", {})
	wind = w.get("wind", {})
	sys_ = w.get("sys", {})
	weather = (w.get("weather") or [{}])[0]

	def hhmm(key):
		return local_time(sys_[key], tz).strftime("%H:%M") if key in sys_ else "n/a"

	when, weekday = "N/A", None
	if "dt" in w:
		t = local_time(w["dt"], tz)
		when = "%d/%d/%d %s" % (t.day, t.month, t.year, t.strftime("%H:%M:%S"))
		weekday = WEEKDAYS[t.weekday()]
	speed = wind.get("speed")
	return {
		"city": w.get("name", "Unknown"),
		"country": sys_.get("country", ""),
		"when": when,
		"weekday": weekday,
		"temp": main.get("temp"),
		"feels_like": main.get("feels_like"),
		"humidity": fmt_int(main.get("humidity")),
		"pressure": fmt_int(main.get("pressure")),
		"wind_dir": degree2wind(wind["deg"]) if "deg" in wind else "",
		"wind_speed": fmt_int(None if speed is None else speed * UNITS[units]["wind_factor"]),
		"text": weather.get("main", "N/A"),
		"icon": weather.get("icon", ""),
		"sunrise": hhmm("sunrise"),
		"sunset": hhmm("sunset"),
	}


def parse_forecast(f):
	"""(daily, hourly) from the /forecast response (3-hour steps).

	hourly: the first HOURLY_COUNT entries as (local hour, temp, icon code,
	chance of precipitation 0..1 or None, rain + snow in mm over the 3 hours).
	daily: entries grouped by local date as (weekday, high, low, icon), where the
	icon is the most frequent 2-character code of that day (ties: lowest code).
	The first entry is the date of the first forecast step: usually today
	(only its remaining hours), tomorrow late in the evening.
	"""
	tz = f.get("city", {}).get("timezone", 0)
	items = f.get("list", [])
	hourly = []
	days = {}
	order = []
	for item in items:
		t = local_time(item["dt"], tz)
		m = item.get("main", {})
		temp = m.get("temp")
		hi = m.get("temp_max", temp)
		lo = m.get("temp_min", temp)
		icon = ((item.get("weather") or [{}])[0]).get("icon", "")
		if len(hourly) < HOURLY_COUNT:
			mm = sum((item.get(k) or {}).get("3h", 0) for k in ("rain", "snow"))
			hourly.append((t.hour, temp, icon, item.get("pop"), mm))
		key = t.date()
		if key not in days:
			days[key] = {"weekday": WEEKDAYS[t.weekday()], "high": hi, "low": lo, "icons": {}}
			order.append(key)
		d = days[key]
		d["high"] = max(d["high"], hi)
		d["low"] = min(d["low"], lo)
		code = icon[:2]
		d["icons"][code] = d["icons"].get(code, 0) + 1
	daily = []
	for key in order:
		d = days[key]
		icon = max(sorted(d["icons"]), key=lambda c: d["icons"][c]) if d["icons"] else ""
		daily.append((d["weekday"], d["high"], d["low"], icon))
	return daily, hourly


def icon_name(code, force_day=False):
	"""OpenWeatherMap icon code (e.g. "10n") -> file name in icons/ (no extension)."""
	names = {
		"01": "sunny", "02": "partlysunny", "03": "cloudy", "04": "cloudy",
		"09": "rain", "10": "rain", "11": "tstorms", "13": "snow", "50": "fog",
	}
	name = names.get(code[:2], "dummy")
	if not force_day and code.endswith("n") and name in ("sunny", "partlysunny"):
		name += "_night"
	return name


# -- drawing helpers ---------------------------------------------------------
# Text positions are baselines (anchor "ls" = left, "ms" = middle, "rs" = right).

def fit_size(text, name, size, max_w, min_size=16):
	"""Largest size <= size at which text is at most max_w wide."""
	while size > min_size and load_font(name, size).getlength(text) > max_w:
		size -= 1
	return size


def text(d, xy, s, size, fill=BLACK, anchor="ls", name=TEXT_FONT):
	d.text(xy, s, font=load_font(name, size), fill=fill, anchor=anchor)


def triangle(d, x, base, up, size):
	"""Filled triangle of width/height size, sitting on the text baseline."""
	if up:
		d.polygon([(x, base), (x + size, base), (x + size / 2, base - size)], fill=BLACK)
	else:
		d.polygon([(x, base - size), (x + size, base - size), (x + size / 2, base)], fill=BLACK)


def paste_center(img, icon, cx, cy):
	img.paste(icon, (round(cx - icon.width / 2), round(cy - icon.height / 2)))


def ink_box(font, s):
	"""(left, top, right, bottom) of the pixels s actually inks, relative to its
	baseline origin. font.getbbox() with the BASIC layout returns the glyph cell
	(e.g. a minus spans from its top down to the baseline), not the ink."""
	mask, (ox, oy) = font.getmask2(s, anchor="ls")
	bbox = mask.getbbox()
	if not bbox:
		return (0, 0, 0, 0)
	return (ox + bbox[0], oy + bbox[1], ox + bbox[2], oy + bbox[3])


def draw_big_temp(d, x, top, value, unit, max_w, max_h, max_size):
	"""The big temperature, fitted into the max_w x max_h box at (x, top): its
	drawn outline (sign, digits and unit together) is centered horizontally and
	starts at the top. A negative sign is drawn as a bar narrower than the
	font's minus, so negative values can stay larger; the unit (e.g. "°C") is
	small, aligned with the top of the digits.

	The group, left to right (bar and bar_gap only for negative values):
		| bar | bar_gap | digits | unit_gap | unit |
	"""
	# The sign is drawn separately, so keep only the digits as text.
	if value is None:
		digits, negative = "--", False
	else:
		rounded = int(round(value))
		digits, negative = str(abs(rounded)), rounded < 0
	# All *_left/_top/_right/_bottom values are edges of the drawn pixels relative
	# to the text's origin (left end of its baseline). y grows downwards, so
	# anything above the baseline is negative.
	unit_font = load_font(TEXT_FONT, 30)  # fixed size, only the digits are scaled
	unit_left, unit_top, unit_right, _ = ink_box(unit_font, unit)
	# Find the largest digit size at which the whole group fits into the box.
	size = max_size
	while True:
		digit_font = load_font(BIG_FONT, size)
		digits_left, digits_top, digits_right, digits_bottom = ink_box(digit_font, digits)
		# the bar gets its thickness and height above the baseline from the font's minus
		_, bar_top, _, bar_bottom = ink_box(digit_font, MINUS)
		# the bar's width and the gaps scale with the digits
		bar_w = round(size * 0.32) if negative else 0
		bar_gap = round(size * 0.08) if negative else 0
		unit_gap = round(size * 0.1)
		# outer edges of the whole group, relative to the origin of the digits
		group_left = digits_left - bar_gap - bar_w
		group_right = digits_right + unit_gap + (unit_right - unit_left)
		group_w = group_right - group_left
		digits_h = digits_bottom - digits_top
		# stop at size 40 even if it is still too wide, so it stays readable
		if (group_w <= max_w and digits_h <= max_h) or size <= 40:
			break
		size -= 2
	# Center the group: half of the unused width goes to its left (none if the
	# group is wider than the box, so it never moves left into the icon).
	margin = max(0, (max_w - group_w) // 2)
	# Origin of the digits: subtracting group_left and digits_top puts the drawn
	# pixels, not the origin, at x + margin and top.
	origin_x = x + margin - group_left
	baseline = top - digits_top
	if negative:
		bar_x = origin_x + group_left
		# rectangle() includes its right and bottom edges, hence the -1
		d.rectangle((bar_x, baseline + bar_top, bar_x + bar_w - 1, baseline + bar_bottom - 1), fill=BLACK)
	d.text((origin_x, baseline), digits, font=digit_font, fill=BLACK, anchor="ls")
	# The unit has its own origin: its left edge is unit_gap after the digits and
	# its top is level with theirs.
	unit_x = origin_x + digits_right + unit_gap - unit_left
	d.text((unit_x, top - unit_top), unit, font=unit_font, fill=BLACK, anchor="ls")


def draw_line(d, x, base, parts, size, max_w):
	"""One line of text pieces at baseline base, shrunk together to fit max_w.
	parts: strings, or "up" / "down" for a sunrise / sunset triangle."""
	def width(sz):
		f = load_font(TEXT_FONT, sz)
		return sum(round(sz * 0.75) if p in ("up", "down") else f.getlength(p) for p in parts)
	while size > 16 and width(size) > max_w:
		size -= 1
	f = load_font(TEXT_FONT, size)
	for p in parts:
		if p in ("up", "down"):
			tri = round(size * 0.55)
			triangle(d, x + round(size * 0.05), base - round(size * 0.05), p == "up", tri)
			x += round(size * 0.75)
		else:
			d.text((x, base), p, font=f, fill=BLACK, anchor="ls")
			x += f.getlength(p)


# -- layout ------------------------------------------------------------------
#  y 0..44     header: city, observation time (top-right kept free for the device)
#  y 50..330   left (x 15..600): icon, big temperature, condition lines
#              right (x 635..945, line at x 620): today and the next 4 days
#  y 335..540  strip: 5 x 3-hour slots (time, temperature, icon, precipitation chance
#              and amount), 191px cells

STRIP_X = 8      # left edge of the first strip cell
STRIP_CELL = 191


def draw_header(d, c):
	s = "%s, %s @ %s" % (c["city"], c["country"], c["when"]) if c["country"] else "%s @ %s" % (c["city"], c["when"])
	text(d, (15, 30), s, fit_size(s, TEXT_FONT, 23, HEADER_MAX_X - 15))


def draw_current(img, d, c, units):
	paste_center(img, load_strip_icon(icon_name(c["icon"]), (120, 95)), 83, 117)
	draw_big_temp(d, 175, 62, c["temp"], DEGREE + UNITS[units]["temp"], 425, 125, 220)
	parts = ["Feels like: %s   " % fmt_temp(c["feels_like"]), "up", c["sunrise"] + "  ", "down", c["sunset"]]
	draw_line(d, 15, 235, parts, 27, 600 - 15)
	# details table: headers over values, one column each
	cols = [
		(15, "Pressure", "%s hPa" % c["pressure"]),
		(190, "Humidity", "%s%%" % c["humidity"]),
		(345, "Wind", ", ".join(v for v in (c["wind_dir"], "%s %s" % (c["wind_speed"], UNITS[units]["wind"])) if v)),
	]
	for i, (x, label, value) in enumerate(cols):
		right = cols[i + 1][0] - 15 if i + 1 < len(cols) else 600
		text(d, (x, 274), label, 22, GRAY)
		text(d, (x, 308), value, fit_size(value, TEXT_FONT, 27, right - x))


def draw_daily(img, d, days):
	d.line((620, 70, 620, 318), fill=LIGHT)
	for i, (wd, hi, lo, icon) in enumerate(days[:DAILY_COUNT]):
		base = 100 + i * 52
		text(d, (635, base), wd, 27)
		paste_center(img, load_icon("sm_" + icon_name(icon, True)), 760, base - 10)
		s = "%s / %s" % (fmt_temp(hi), fmt_temp(lo))
		text(d, (815, base), s, fit_size(s, TEXT_FONT, 27, 945 - 815))


def draw_strip(img, d, hourly):
	for i, (hour, temp, icon, pop, mm) in enumerate(hourly[:HOURLY_COUNT]):
		x = STRIP_X + i * STRIP_CELL
		if i:
			d.line((x, 350, x, 539), fill=LIGHT)
		text(d, (x + 15, 370), "%d:00" % hour, 27)
		v = fmt_temp(temp)
		text(d, (x + STRIP_CELL - 15, 370), v, fit_size(v, TEXT_FONT, 27, 80), BLACK, "rs")
		paste_center(img, load_strip_icon(icon_name(icon), (115, 82)), x + STRIP_CELL / 2, 435)
		# precipitation: chance, plus the amount when there is any
		p = "%d%%" % round(pop * 100) if pop is not None else ""
		if mm >= 0.05:
			p = (p + " · " if p else "") + "%.1f mm" % mm
		if p:
			text(d, (x + STRIP_CELL / 2, 517), p, fit_size(p, TEXT_FONT, 24, STRIP_CELL - 20), BLACK, "ms")


def today_and_next(c, daily):
	"""DAILY_COUNT days starting today; today's high/low include the current
	temperature, and today is taken from the current conditions if the
	forecast already starts tomorrow."""
	days = list(daily)
	temp = c["temp"]
	if c["weekday"] and (not days or days[0][0] != c["weekday"]):
		days.insert(0, (c["weekday"], temp, temp, c["icon"]))
	elif days and temp is not None:
		wd, hi, lo, icon = days[0]
		days[0] = (wd, max(hi, temp), min(lo, temp), icon)
	return days[:DAILY_COUNT]


def render(weather, forecast, units="metric"):
	"""Return a 960x540 mode "L" image (0 = black, 255 = white)."""
	img = Image.new("L", (WIDTH, HEIGHT), 255)
	d = ImageDraw.Draw(img)
	c = parse_conditions(weather, units)
	daily, hourly = parse_forecast(forecast)
	draw_header(d, c)
	draw_current(img, d, c, units)
	draw_daily(img, d, today_and_next(c, daily))
	draw_strip(img, d, hourly)
	return img


# -- output ------------------------------------------------------------------

def pack_4bpp(img):
	"""Pack a mode "L" 960x540 image into the firmware's framebuffer format.

	Per components/epd_driver/src/epd_driver.c (epd_draw_pixel): byte index =
	y * EPD_WIDTH / 2 + x / 2, row-major, no row padding. Even x -> LOW nibble,
	odd x -> HIGH nibble. Nibble 0x0 = black, 0xF = white.
	So nibble = gray >> 4 and byte = left | (right << 4).
	"""
	if img.mode != "L":
		img = img.convert("L")
	if img.size != (WIDTH, HEIGHT):
		raise ValueError("image must be %dx%d" % (WIDTH, HEIGHT))
	px = img.tobytes()
	out = bytes(((l >> 4) & 0x0F) | (r & 0xF0) for l, r in zip(px[0::2], px[1::2]))
	assert len(out) == IMAGE_SIZE
	return out


def unpack_4bpp(data):
	"""Inverse of pack_4bpp, returns a mode "L" image (nibble n -> n * 17)."""
	assert len(data) == IMAGE_SIZE
	px = bytearray(WIDTH * HEIGHT)
	px[0::2] = bytes((b & 0x0F) * 17 for b in data)
	px[1::2] = bytes((b >> 4) * 17 for b in data)
	return Image.frombytes("L", (WIDTH, HEIGHT), bytes(px))


def write_atomic(path, data):
	"""Write via a temp file + rename so readers never see a partial image."""
	tmp = path + ".tmp"
	with open(tmp, "wb") as f:
		f.write(data)
	os.replace(tmp, path)


def generate(out_dir, keep, png, cfg, offline=None, save_json=None):
	os.makedirs(out_dir, exist_ok=True)
	weather, forecast = load_offline(offline) if offline else fetch(cfg)
	if save_json:
		os.makedirs(save_json, exist_ok=True)
		for name, obj in (("weather.json", weather), ("forecast.json", forecast)):
			write_atomic(os.path.join(save_json, name), json.dumps(obj, indent=1).encode("utf-8"))
	data = pack_4bpp(render(weather, forecast, cfg["units"]))
	name = PREFIX + datetime.datetime.now().strftime("%Y%m%d_%H%M%S")
	path = os.path.join(out_dir, name + SUFFIX)
	write_atomic(path, data)
	if png:
		unpack_4bpp(data).save(os.path.join(out_dir, name + ".png"))
	# prune: names sort chronologically
	old = sorted(glob.glob(os.path.join(out_dir, PREFIX + "*" + SUFFIX)))
	for p in old[:-keep]:
		os.remove(p)
		png_path = p[:-len(SUFFIX)] + ".png"
		if os.path.exists(png_path):
			os.remove(png_path)
	return path


def main():
	ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
	ap.add_argument("--out-dir", default="images", help="directory the images are written to")
	ap.add_argument("--interval", type=float, default=0, metavar="SEC",
		help="regenerate every SEC seconds (default: generate once and exit)")
	ap.add_argument("--keep", type=int, default=5, help="number of images to keep")
	ap.add_argument("--config", default=os.path.join(BASE_DIR, "config.json"),
		help="JSON config (default: config.json next to this script)")
	ap.add_argument("--png", action="store_true", help="also write a preview PNG next to each image")
	ap.add_argument("--offline", metavar="DIR",
		help="render from DIR/weather.json and DIR/forecast.json instead of calling the API")
	ap.add_argument("--save-json", metavar="DIR", help="save the API responses to DIR (for --offline)")
	args = ap.parse_args()

	if args.offline and not os.path.exists(args.config):
		cfg = {"units": "metric"}
	else:
		cfg = load_config(args.config)
	try:
		while True:
			try:
				print(generate(args.out_dir, max(1, args.keep), args.png, cfg, args.offline, args.save_json), flush=True)
			except Exception as e:  # keep the previous image
				print("generate failed: %s: %s" % (type(e).__name__, e), file=sys.stderr, flush=True)
				if args.interval <= 0:
					return 1
			if args.interval <= 0:
				break
			time.sleep(args.interval)
	except KeyboardInterrupt:
		pass
	return 0


if __name__ == "__main__":
	sys.exit(main())
