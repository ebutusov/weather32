#pragma once

#include <cstddef>
#include <cstdint>
#include <string>

// GET url and read the body directly into dst. Sends "Accept-Encoding: deflate":
// a response with "Content-Encoding: deflate" (zlib stream) is inflated into dst,
// anything else is read as is. Succeeds (returns 1) only if the status is 200 and
// the body yields exactly `expected` bytes (uncompressed: content-length must be
// `expected` too); otherwise returns 0 (dst may be partially written).
int http_get_to_buffer(const char *url, uint8_t *dst, size_t expected, int timeout_ms = 20000);
