// SPDX-License-Identifier: MPL-2.0

#pragma once

#include <nanobind/nanobind.h>

#include <concepts>
#include <cstdint>
#include <optional>
#include <string>
#include <utility>

namespace aiolibdatachannel {
namespace nb = nanobind;

void bind_peer_connection(nb::module_ &m);
void bind_data_channel(nb::module_ &m);
void clear_inboxes();

int check(int rc, const char *ctx);
std::optional<std::string> read_string(int id, int (*getter)(int, char *, int), const char *ctx);

// Reject values that would wrap when passed to libdatachannel's C API.
template <std::integral To> To checked_cast(std::integral auto value, const char *message) {
    if (!std::in_range<To>(value)) {
        throw nb::value_error(message);
    }
    return static_cast<To>(value);
}

// Callback "kind" tags shared with the Python dispatcher. Keep these
// numerically stable — the Python test double uses the same values.
enum CallbackKind : std::uint8_t {
    CB_LOCAL_DESCRIPTION = 0,
    CB_LOCAL_CANDIDATE = 1,
    CB_STATE_CHANGE = 2,
    CB_ICE_STATE_CHANGE = 3,
    CB_GATHERING_STATE_CHANGE = 4,
    CB_SIGNALING_STATE_CHANGE = 5,
    CB_DATA_CHANNEL = 6,
    CB_DC_OPEN = 7,
    CB_DC_CLOSED = 8,
    CB_DC_ERROR = 9,
    CB_DC_MESSAGE = 10,
    CB_DC_BUFFERED_AMOUNT_LOW = 11,
    CB_LOG = 12,
};

// Only the module dispatcher holds a Python reference. Worker threads must
// acquire the GIL before constructing Python arguments or calling Python.
// Conversion is synchronous, so C strings remain valid until nanobind copies them.
void call_dispatcher(const nb::tuple &args);

template <typename... Args> void dispatch(CallbackKind kind, const Args &...args) {
    nb::gil_scoped_acquire gil;
    call_dispatcher(nb::make_tuple(static_cast<int>(kind), args...));
}

// Workers may be waiting for the GIL inside dispatch(). Release it around
// blocking rtc calls, then reacquire it before check() can raise a Python error.
decltype(auto) no_gil(std::invocable auto &&f) {
    nb::gil_scoped_release release;
    return f();
}

// Callback setters also take libdatachannel locks and can invoke the
// callback synchronously if the channel is already open.
template <typename Setter, typename Callback>
void bind_callback(nb::module_ &m, const char *name, Setter setter, Callback callback,
                   const char *ctx) {
    m.def(name, [=](int id, bool enable) {
        check(no_gil([=] { return setter(id, enable ? callback : nullptr); }), ctx);
    });
}

} // namespace aiolibdatachannel
