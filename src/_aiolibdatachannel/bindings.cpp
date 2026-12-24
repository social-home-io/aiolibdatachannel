// SPDX-License-Identifier: MPL-2.0

// The Python layer owns the handle registry and exposes the object-oriented
// API. This module binds flat functions and routes all events to one dispatcher.
#include "bindings.h"

#include <nanobind/stl/string.h>
#include <rtc/rtc.h>

#include <mutex>
#include <utility>

namespace aiolibdatachannel {
namespace {

std::mutex g_dispatcher_mutex;
nb::object g_dispatcher;

void register_dispatcher(nb::object fn) {
    if (fn.is_none()) {
        fn = nb::object();
    }
    // Drop the old reference after unlocking. Its finalizer can call back here.
    std::lock_guard lock(g_dispatcher_mutex);
    std::swap(g_dispatcher, fn);
}

void RTC_API tr_log(rtcLogLevel level, const char *message) {
    dispatch(CB_LOG, static_cast<int>(level), message ? message : "");
}

[[noreturn]] void raise_rtc_error(int code, const char *ctx) {
    const char *reason;
    switch (code) {
    case RTC_ERR_INVALID:
        reason = "invalid argument";
        break;
    case RTC_ERR_FAILURE:
        reason = "runtime failure";
        break;
    case RTC_ERR_NOT_AVAIL:
        reason = "not available";
        break;
    case RTC_ERR_TOO_SMALL:
        reason = "buffer too small";
        break;
    default:
        reason = "unknown error";
        break;
    }
    std::string msg = std::string(ctx) + ": " + reason + " (" + std::to_string(code) + ")";
    nb::object exc_cls = nb::module_::import_("aiolibdatachannel.exceptions").attr("RTCError");
    PyErr_SetObject(exc_cls.ptr(), nb::make_tuple(msg, code).ptr());
    throw nb::python_error();
}

} // namespace

void call_dispatcher(const nb::tuple &args) {
    // Keep the callable alive through error reporting even if it unregisters itself.
    nb::object dispatcher;
    {
        std::lock_guard lock(g_dispatcher_mutex);
        dispatcher = g_dispatcher;
    }
    if (!dispatcher.is_valid()) {
        return;
    }
    nb::object result = nb::steal(PyObject_CallObject(dispatcher.ptr(), args.ptr()));
    if (!result.is_valid()) {
        PyErr_WriteUnraisable(dispatcher.ptr());
    }
}

int check(int rc, const char *ctx) {
    if (rc < 0)
        raise_rtc_error(rc, ctx);
    return rc;
}

std::optional<std::string> read_string(int id, int (*getter)(int, char *, int), const char *ctx) {
    int required = getter(id, nullptr, 0);
    if (required == RTC_ERR_NOT_AVAIL)
        return std::nullopt;
    if (required < 0)
        raise_rtc_error(required, ctx);
    if (required == 0)
        return std::string();
    // Both lengths include the trailing NUL. The value may have shrunk
    // between the size query and the read.
    std::string buf(required, '\0');
    int written = check(getter(id, buf.data(), required), ctx);
    buf.resize(written > 0 ? written - 1 : 0);
    return buf;
}

} // namespace aiolibdatachannel

NB_MODULE(_native, m) {
    using namespace aiolibdatachannel;
    m.doc() = "nanobind binding over libdatachannel (internal, unstable)";
    m.def("register_dispatcher", &register_dispatcher, nb::arg("fn").none(),
          "Register the module-level Python dispatcher. Passing None "
          "clears it — callers should do that before interpreter exit "
          "so late callbacks become no-ops.");

    bind_peer_connection(m);
    bind_data_channel(m);

    // ---- Logger ----------------------------------------------------------

    m.def("init_logger", [](int level, bool enable) {
        no_gil([=] { rtcInitLogger(static_cast<rtcLogLevel>(level), enable ? tr_log : nullptr); });
    });

    // ---- libdatachannel lifecycle ---------------------------------------

    m.def("preload", []() {
        // Spins up the worker thread pool — can block for tens of ms.
        no_gil([] { rtcPreload(); });
    });
    m.def("cleanup", []() {
        no_gil([] {
            rtcCleanup();
            clear_inboxes();
        });
    });
    m.def("set_thread_pool_size",
          [](int count) { return check(rtcSetThreadPoolSize(count), "rtcSetThreadPoolSize"); });

    m.attr("ERR_SUCCESS") = RTC_ERR_SUCCESS;
    m.attr("ERR_INVALID") = RTC_ERR_INVALID;
    m.attr("ERR_FAILURE") = RTC_ERR_FAILURE;
    m.attr("ERR_NOT_AVAIL") = RTC_ERR_NOT_AVAIL;
    m.attr("ERR_TOO_SMALL") = RTC_ERR_TOO_SMALL;

    // Export the callback-kind enum values so Python can switch on them.
    m.attr("CB_LOCAL_DESCRIPTION") = int(CB_LOCAL_DESCRIPTION);
    m.attr("CB_LOCAL_CANDIDATE") = int(CB_LOCAL_CANDIDATE);
    m.attr("CB_STATE_CHANGE") = int(CB_STATE_CHANGE);
    m.attr("CB_ICE_STATE_CHANGE") = int(CB_ICE_STATE_CHANGE);
    m.attr("CB_GATHERING_STATE_CHANGE") = int(CB_GATHERING_STATE_CHANGE);
    m.attr("CB_SIGNALING_STATE_CHANGE") = int(CB_SIGNALING_STATE_CHANGE);
    m.attr("CB_DATA_CHANNEL") = int(CB_DATA_CHANNEL);
    m.attr("CB_DC_OPEN") = int(CB_DC_OPEN);
    m.attr("CB_DC_CLOSED") = int(CB_DC_CLOSED);
    m.attr("CB_DC_ERROR") = int(CB_DC_ERROR);
    m.attr("CB_DC_MESSAGE") = int(CB_DC_MESSAGE);
    m.attr("CB_DC_BUFFERED_AMOUNT_LOW") = int(CB_DC_BUFFERED_AMOUNT_LOW);
    m.attr("CB_LOG") = int(CB_LOG);
}
