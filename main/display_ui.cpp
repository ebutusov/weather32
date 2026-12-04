#include "display_ui.h"

#include <cstring>

#include "freertos/FreeRTOS.h"
#include "freertos/task.h"

#include "esp_heap_caps.h"
#include "esp_log.h"
#include "esp_system.h"

#include "epd_driver.h"

#include "fonts/opensans12b.h"
#include "fonts/opensans36b.h"
#include "fonts/opensans56b.h"

static const char *TAG = "display";

static uint8_t *g_framebuffer = NULL;
static GFXfont *g_current_font = (GFXfont *)&OpenSans12B;

static void setFont(const GFXfont &font) {
	g_current_font = (GFXfont *)&font;
}

static void textAt(uint16_t x, uint16_t y, const char *text) {
	int32_t cur_x = x, cur_y = y;
	writeln(g_current_font, text, &cur_x, &cur_y, g_framebuffer);
}

static void textAt(uint16_t x, uint16_t y, const std::string &text) {
	textAt(x, y, text.c_str());
}

void display_draw_error(const std::string &txt) {
	setFont(OpenSans12B);
	textAt(150, 200, txt);
}

void display_draw_boot_info(int boot_counter, int reset_reason) {
	std::string txt = "[b: " + std::to_string(boot_counter) + ", r: " + std::to_string(reset_reason) + "]";
	int32_t x = 0, y = 0, x1, y1, w, h; // x, y: drawing origin (input)
	get_text_bounds(&OpenSans12B, txt.c_str(), &x, &y, &x1, &y1, &w, &h, NULL);
	setFont(OpenSans12B);
	textAt(EPD_WIDTH - 15 - w, 30, txt);
}

// Text in a 4-bit gray level (0 = black, 15 = white) on a uniform background
// level: the driver paints each glyph's whole box, blank pixels in bg.
static void textColored(const GFXfont &font, int32_t x, int32_t y, const std::string &text, uint8_t fg, uint8_t bg = 15) {
	FontProperties props = {};
	props.fg_color = fg;
	props.bg_color = bg;
	props.fallback_glyph = '?';
	write_mode(&font, text.c_str(), &x, &y, g_framebuffer, BLACK_ON_WHITE, &props);
}

static int32_t textWidth(const GFXfont &font, const std::string &text) {
	int32_t x = 0, y = 0, x1, y1, w, h; // x, y: drawing origin (input)
	get_text_bounds(&font, text.c_str(), &x, &y, &x1, &y1, &w, &h, NULL);
	return w;
}

// 960x540: black title band, then label / value rows (values large enough to read
// from a distance), a footer with the way out. Baselines are y coordinates.
void display_show_maintenance_info(const std::string &ssid, const std::string &pass, const std::string &ip, const std::string &mdns_host) {
	const int32_t x_label = 40, x_value = 300;

	epd_fill_rect(0, 0, EPD_WIDTH, 100, 0x00, g_framebuffer);
	textColored(OpenSans56B, 40, 70, "MAINTENANCE MODE", 15, 0);
	textColored(OpenSans12B, EPD_WIDTH - 40 - textWidth(OpenSans12B, "Weather32"), 66, "Weather32", 11, 0);

	textColored(OpenSans12B, x_label, 190, "WiFi network", 6);
	textColored(OpenSans56B, x_value, 190, ssid, 0);
	textColored(OpenSans12B, x_label, 280, "Password", 6);
	textColored(OpenSans56B, x_value, 280, pass, 0);

	textColored(OpenSans12B, x_label, 370, "Open in browser", 6);
	if (!mdns_host.empty()) {
		textColored(OpenSans56B, x_value, 370, "http://" + mdns_host, 0);
		textColored(OpenSans36B, x_value, 420, "or http://" + ip, 4);
	} else {
		textColored(OpenSans56B, x_value, 370, "http://" + ip, 0);
	}

	epd_draw_hline(40, 470, EPD_WIDTH - 80, 0xAA, g_framebuffer);
	textColored(OpenSans12B, x_label, 512, "Release GPIO 21 and reset the station to leave maintenance mode.", 4);
}

void display_init() {
	g_framebuffer = (uint8_t *)heap_caps_calloc(1, EPD_WIDTH * EPD_HEIGHT / 2, MALLOC_CAP_SPIRAM);
	if (!g_framebuffer) {
		ESP_LOGE(TAG, "framebuffer allocation failed !!!");
		while (1) {
			vTaskDelay(pdMS_TO_TICKS(1000));
		}
	}
	display_clear_framebuffer();

	// keep the delays to avoid brownout
	epd_init();
	vTaskDelay(pdMS_TO_TICKS(100));
}

uint8_t *display_framebuffer() {
	return g_framebuffer;
}

size_t display_framebuffer_size() {
	return EPD_WIDTH * EPD_HEIGHT / 2;
}

void display_clear_framebuffer() {
	memset(g_framebuffer, 0xFF, EPD_WIDTH * EPD_HEIGHT / 2);
}

void display_update() {
	epd_draw_grayscale_image(epd_full_screen(), g_framebuffer);
}
