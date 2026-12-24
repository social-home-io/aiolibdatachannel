// SPDX-License-Identifier: MPL-2.0

#include "bindings.h"

#include <nanobind/stl/optional.h>
#include <nanobind/stl/string.h>

#include <cstdint>
#include <cstring>
#include <mutex>
#include <unordered_map>
#include <vector>

#include <rtc/rtc.h>

namespace aiolibdatachannel {
namespace {

// Releases a Py_buffer on scope exit, including when check() throws.
struct BufferRelease {
    Py_buffer *view;
    ~BufferRelease() { PyBuffer_Release(view); }
};

void RTC_API tr_dc_open(int id, void *) { dispatch(CB_DC_OPEN, id); }

void RTC_API tr_dc_closed(int id, void *) { dispatch(CB_DC_CLOSED, id); }

void RTC_API tr_dc_error(int id, const char *err, void *) {
    dispatch(CB_DC_ERROR, id, err ? err : "");
}

// ---- Received-message inbox --------------------------------------------
//
// The message trampoline is the hot path: one call per received message.
// It does NOT take the GIL per message. It copies the payload (only valid
// during the callback) into the channel's inbox under a plain mutex, and
// takes the GIL to fire CB_DC_MESSAGE only when the inbox goes from empty
// to non-empty. The loop thread then collects the whole batch with
// ``take_messages`` — one GIL round-trip on the worker and one loop
// wake-up per burst instead of per message.
//
// No lost wake-up: the empty check and ``take_messages``' swap happen
// under the same mutex, so a message pushed after a take sees an empty
// inbox and fires again. The worst race is a take that finds nothing.
// The inbox holds C++ strings only — still no Python state per handle.

struct InboxMsg {
    std::string data;
    bool text;
};

std::mutex g_inbox_mutex;
std::unordered_map<int, std::vector<InboxMsg>> g_inbox;

void RTC_API tr_dc_message(int id, const char *data, int size, void *) {
    bool wake;
    {
        std::lock_guard lock(g_inbox_mutex);
        auto &q = g_inbox[id];
        wake = q.empty();
        if (size < 0) {
            // Null-terminated text payload.
            q.push_back({.data = data ? data : "", .text = true});
        } else {
            // Binary payload of known length.
            q.push_back({.data = std::string(data, static_cast<size_t>(size)), .text = false});
        }
    }
    if (wake) {
        dispatch(CB_DC_MESSAGE, id);
    }
}

void drop_inbox(int dc) {
    std::lock_guard lock(g_inbox_mutex);
    g_inbox.erase(dc);
}

void RTC_API tr_dc_buffered_amount_low(int id, void *) { dispatch(CB_DC_BUFFERED_AMOUNT_LOW, id); }

} // namespace

void clear_inboxes() {
    std::lock_guard lock(g_inbox_mutex);
    g_inbox.clear();
}

void bind_data_channel(nb::module_ &m) {
    m.def(
        "create_data_channel",
        [](int pc, const std::string &label, bool unordered, bool unreliable,
           int max_packet_lifetime, int max_retransmits, const std::string &protocol,
           bool negotiated, bool manual_stream, int stream) {
            const rtcDataChannelInit init{
                .reliability =
                    {
                        .unordered = unordered,
                        .unreliable = unreliable,
                        .maxPacketLifeTime = checked_cast<unsigned int>(
                            max_packet_lifetime, "max_packet_lifetime_ms must be non-negative"),
                        .maxRetransmits = checked_cast<unsigned int>(
                            max_retransmits, "max_retransmits must be non-negative"),
                    },
                .protocol = protocol.empty() ? nullptr : protocol.c_str(),
                .negotiated = negotiated,
                .manualStream = manual_stream,
                .stream = checked_cast<std::uint16_t>(stream, "stream_id must fit in 16 bits"),
            };

            int handle = no_gil([&] { return rtcCreateDataChannelEx(pc, label.c_str(), &init); });
            return check(handle, "rtcCreateDataChannelEx");
        },
        nb::arg("pc"), nb::arg("label"), nb::arg("unordered") = false,
        nb::arg("unreliable") = false, nb::arg("max_packet_lifetime") = 0,
        nb::arg("max_retransmits") = 0, nb::arg("protocol") = std::string(),
        nb::arg("negotiated") = false, nb::arg("manual_stream") = false, nb::arg("stream") = 0);

    m.def("delete_data_channel", [](int dc) {
        no_gil([=] {
            rtcSetOpenCallback(dc, nullptr);
            rtcSetClosedCallback(dc, nullptr);
            rtcSetErrorCallback(dc, nullptr);
            rtcSetMessageCallback(dc, nullptr);
            rtcSetBufferedAmountLowCallback(dc, nullptr);
            rtcDeleteDataChannel(dc);
        });
        // After the delete no trampoline can push for ``dc`` any more.
        drop_inbox(dc);
    });

    // ---- DataChannel callback registration ------------------------------

    bind_callback(m, "set_dc_open_callback", rtcSetOpenCallback, tr_dc_open, "rtcSetOpenCallback");
    bind_callback(m, "set_dc_closed_callback", rtcSetClosedCallback, tr_dc_closed,
                  "rtcSetClosedCallback");
    bind_callback(m, "set_dc_error_callback", rtcSetErrorCallback, tr_dc_error,
                  "rtcSetErrorCallback");
    bind_callback(m, "set_dc_message_callback", rtcSetMessageCallback, tr_dc_message,
                  "rtcSetMessageCallback");
    bind_callback(m, "set_dc_buffered_amount_low_callback", rtcSetBufferedAmountLowCallback,
                  tr_dc_buffered_amount_low, "rtcSetBufferedAmountLowCallback");

    // ---- DataChannel I/O -------------------------------------------------

    // Binary message from any C-contiguous buffer (bytes, bytearray,
    // memoryview, ...): no copy into an intermediate ``bytes``. The view
    // pins the buffer — a bytearray cannot be resized while we hold it —
    // so the GIL can be released around the send.
    m.def("send_bytes", [](int dc, nb::handle data) {
        Py_buffer view;
        if (PyObject_GetBuffer(data.ptr(), &view, PyBUF_C_CONTIGUOUS) != 0) {
            throw nb::python_error();
        }
        BufferRelease release{&view};
        const auto *buf = static_cast<const char *>(view.buf);
        const int size = checked_cast<int>(view.len, "message too large");
        check(no_gil([&] { return rtcSendMessage(dc, buf, size); }), "rtcSendMessage");
    });

    // Text message. libdatachannel takes text as a NUL-terminated string
    // (size < 0), so a NUL inside the text would silently cut it short:
    // refuse it instead. The UTF-8 comes straight from the str (CPython
    // caches it and keeps it NUL-terminated) — no std::string copy.
    m.def("send_text", [](int dc, const nb::str &text) {
        Py_ssize_t len = 0;
        const char *utf8 = PyUnicode_AsUTF8AndSize(text.ptr(), &len);
        if (utf8 == nullptr)
            throw nb::python_error();
        if (std::memchr(utf8, '\0', static_cast<size_t>(len)) != nullptr) {
            throw nb::value_error("a text message cannot contain a NUL character; "
                                  "send bytes instead");
        }
        check(no_gil([&] { return rtcSendMessage(dc, utf8, -1); }), "rtcSendMessage");
    });

    // Every message received since the last call, oldest first. Runs on
    // the loop thread; see "Received-message inbox" above.
    m.def("take_messages", [](int dc) {
        std::vector<InboxMsg> batch;
        {
            std::lock_guard lock(g_inbox_mutex);
            auto it = g_inbox.find(dc);
            if (it != g_inbox.end())
                batch.swap(it->second);
        }
        nb::list out;
        for (const auto &msg : batch) {
            PyObject *obj;
            if (msg.text) {
                // A peer sending invalid UTF-8 as text must not break the
                // batch (or the loop callback): replace bad bytes.
                obj = PyUnicode_DecodeUTF8(msg.data.data(),
                                           static_cast<Py_ssize_t>(msg.data.size()), "replace");
            } else {
                obj = PyBytes_FromStringAndSize(msg.data.data(),
                                                static_cast<Py_ssize_t>(msg.data.size()));
            }
            if (obj == nullptr)
                throw nb::python_error();
            out.append(nb::steal(obj));
        }
        return out;
    });

    m.def("is_open", [](int dc) { return bool(rtcIsOpen(dc)); });
    m.def("is_closed", [](int dc) { return bool(rtcIsClosed(dc)); });
    m.def("buffered_amount",
          [](int dc) { return check(rtcGetBufferedAmount(dc), "rtcGetBufferedAmount"); });
    m.def("max_message_size",
          [](int dc) { return check(rtcMaxMessageSize(dc), "rtcMaxMessageSize"); });
    m.def("set_buffered_amount_low_threshold", [](int dc, int amount) {
        check(rtcSetBufferedAmountLowThreshold(dc, amount), "rtcSetBufferedAmountLowThreshold");
    });
    m.def("get_dc_label",
          [](int dc) { return read_string(dc, rtcGetDataChannelLabel, "rtcGetDataChannelLabel"); });
    m.def("get_dc_protocol", [](int dc) {
        return read_string(dc, rtcGetDataChannelProtocol, "rtcGetDataChannelProtocol");
    });
    m.def("get_dc_stream",
          [](int dc) { return check(rtcGetDataChannelStream(dc), "rtcGetDataChannelStream"); });
    m.def("close_dc", [](int dc) { no_gil([=] { rtcClose(dc); }); });
}

} // namespace aiolibdatachannel
