#include "net_http_client.h"

#include <cstdlib>
#include <strings.h>

#include "esp_http_client.h"
#include "esp_log.h"
#include "zlib.h"

static const char *TAG = "net_http";

static const size_t READ_CHUNK = 4096; // compressed bytes read per call when inflating

// Response header Content-Encoding: deflate (zlib stream) seen?
static esp_err_t on_http_event(esp_http_client_event_t *evt) {
	if (evt->event_id == HTTP_EVENT_ON_HEADER && evt->header_key && evt->header_value &&
			strcasecmp(evt->header_key, "Content-Encoding") == 0) {
		*(bool *)evt->user_data = strcasecmp(evt->header_value, "deflate") == 0;
	}
	return ESP_OK;
}

// Uncompressed body: content-length must be expected, read straight into dst.
static bool read_raw(esp_http_client_handle_t client, int64_t clen, uint8_t *dst, size_t expected) {
	if (clen != (int64_t)expected) {
		ESP_LOGE(TAG, "Unexpected content-length %lld (expected %u)", (long long)clen, (unsigned)expected);
		return false;
	}
	size_t got = 0;
	while (got < expected) {
		int r = esp_http_client_read(client, (char *)dst + got, expected - got);
		if (r <= 0) {
			break;
		}
		got += r;
	}
	ESP_LOGI(TAG, "Received %u of %u bytes", (unsigned)got, (unsigned)expected);
	return got == expected;
}

// zlib-compressed body: inflate into dst, must yield exactly expected bytes.
static bool read_deflate(esp_http_client_handle_t client, uint8_t *dst, size_t expected) {
	uint8_t *in = (uint8_t *)malloc(READ_CHUNK);
	if (!in) {
		ESP_LOGE(TAG, "out of memory");
		return false;
	}
	z_stream zs = {};
	if (inflateInit(&zs) != Z_OK) {
		ESP_LOGE(TAG, "inflateInit failed");
		free(in);
		return false;
	}
	zs.next_out = dst;
	zs.avail_out = expected;
	size_t compressed = 0;
	int zr = Z_OK;
	while (zr == Z_OK) {
		int r = esp_http_client_read(client, (char *)in, READ_CHUNK);
		if (r <= 0) {
			break;
		}
		compressed += r;
		zs.next_in = in;
		zs.avail_in = r;
		// with all of dst as output space, Z_OK means "needs more input";
		// Z_BUF_ERROR here means the stream would produce more than expected
		zr = inflate(&zs, Z_NO_FLUSH);
	}
	size_t out = expected - zs.avail_out;
	ESP_LOGI(TAG, "Received %u compressed bytes, inflated to %u of %u (zlib %d)", (unsigned)compressed, (unsigned)out, (unsigned)expected, zr);
	inflateEnd(&zs);
	free(in);
	return zr == Z_STREAM_END && out == expected;
}

int http_get_to_buffer(const char *url, uint8_t *dst, size_t expected, int timeout_ms) {
	bool deflated = false;
	esp_http_client_config_t config = {};
	config.url = url;
	config.timeout_ms = timeout_ms;
	config.event_handler = on_http_event;
	config.user_data = &deflated;
	esp_http_client_handle_t client = esp_http_client_init(&config);
	if (!client) {
		ESP_LOGE(TAG, "http client init failed");
		return 0;
	}
	esp_http_client_set_header(client, "Accept-Encoding", "deflate");

	ESP_LOGI(TAG, "Getting url: %s", url);

	esp_err_t err = esp_http_client_open(client, 0);
	if (err != ESP_OK) {
		ESP_LOGE(TAG, "Failed to open connection: %s", esp_err_to_name(err));
		esp_http_client_cleanup(client);
		return 0;
	}

	int64_t clen = esp_http_client_fetch_headers(client);
	int status = esp_http_client_get_status_code(client);
	ESP_LOGI(TAG, "HTTP code: %d, content-length: %lld%s", status, (long long)clen, deflated ? ", deflate" : "");

	bool ok = false;
	if (status != 200) {
		ESP_LOGE(TAG, "Unexpected status %d", status);
	} else if (deflated) {
		ok = read_deflate(client, dst, expected);
	} else {
		ok = read_raw(client, clen, dst, expected);
	}

	esp_http_client_close(client);
	esp_http_client_cleanup(client);
	return ok ? 1 : 0;
}
