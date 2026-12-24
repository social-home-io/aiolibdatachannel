// SPDX-License-Identifier: MPL-2.0

#include "bindings.h"

#include <nanobind/stl/optional.h>
#include <nanobind/stl/string.h>
#include <nanobind/stl/vector.h>

#include <cstdint>
#include <vector>

#include <rtc/rtc.h>
#ifdef AIOLIB_USE_OPENSSL
#include <openssl/err.h>
#endif

namespace aiolibdatachannel {
namespace {

void RTC_API tr_local_description(int pc, const char *sdp, const char *type, void *) {
    dispatch(CB_LOCAL_DESCRIPTION, pc, sdp ? sdp : "", type ? type : "");
}

void RTC_API tr_local_candidate(int pc, const char *cand, const char *mid, void *) {
    dispatch(CB_LOCAL_CANDIDATE, pc, cand ? cand : "", mid ? mid : "");
}

void RTC_API tr_state_change(int pc, rtcState state, void *) {
    dispatch(CB_STATE_CHANGE, pc, static_cast<int>(state));
}

void RTC_API tr_ice_state_change(int pc, rtcIceState state, void *) {
    dispatch(CB_ICE_STATE_CHANGE, pc, static_cast<int>(state));
}

void RTC_API tr_gathering_state_change(int pc, rtcGatheringState state, void *) {
    dispatch(CB_GATHERING_STATE_CHANGE, pc, static_cast<int>(state));
}

void RTC_API tr_signaling_state_change(int pc, rtcSignalingState state, void *) {
    dispatch(CB_SIGNALING_STATE_CHANGE, pc, static_cast<int>(state));
}

void RTC_API tr_data_channel(int pc, int dc, void *) { dispatch(CB_DATA_CHANNEL, pc, dc); }

} // namespace

void bind_peer_connection(nb::module_ &m) {
    m.def(
        "create_peer_connection",
        [](const std::vector<std::string> &ice_servers, int port_range_begin, int port_range_end,
           int mtu, int max_message_size, bool enable_ice_tcp, bool disable_auto_negotiation,
           int certificate_type, int ice_transport_policy,
           const std::optional<std::string> &certificate_pem,
           const std::optional<std::string> &key_pem) {
            std::vector<const char *> raw;
            raw.reserve(ice_servers.size());
            for (const auto &s : ice_servers)
                raw.push_back(s.c_str());

            const rtcConfiguration cfg{
                .iceServers = raw.empty() ? nullptr : raw.data(),
                .iceServersCount = checked_cast<int>(raw.size(), "too many ICE servers"),
                .certificateType = static_cast<rtcCertificateType>(certificate_type),
                .certificatePemFile = certificate_pem ? certificate_pem->c_str() : nullptr,
                .keyPemFile = key_pem ? key_pem->c_str() : nullptr,
                .iceTransportPolicy = static_cast<rtcTransportPolicy>(ice_transport_policy),
                .enableIceTcp = enable_ice_tcp,
                .disableAutoNegotiation = disable_auto_negotiation,
                .portRangeBegin = checked_cast<std::uint16_t>(
                    port_range_begin, "port_range_begin must be between 0 and 65535"),
                .portRangeEnd = checked_cast<std::uint16_t>(
                    port_range_end, "port_range_end must be between 0 and 65535"),
                .mtu = mtu,
                .maxMessageSize = max_message_size,
            };

            int handle = no_gil([&] {
                int result = rtcCreatePeerConnection(&cfg);
#ifdef AIOLIB_USE_OPENSSL
                // The final PEM chain read leaves an error that can break Python's next TLS call.
                if (certificate_pem)
                    ERR_clear_error();
#endif
                return result;
            });
            return check(handle, "rtcCreatePeerConnection");
        },
        nb::arg("ice_servers"), nb::arg("port_range_begin") = 0, nb::arg("port_range_end") = 0,
        nb::arg("mtu") = 0, nb::arg("max_message_size") = 0, nb::arg("enable_ice_tcp") = false,
        nb::arg("disable_auto_negotiation") = true, nb::arg("certificate_type") = 0,
        nb::arg("ice_transport_policy") = 0, nb::arg("certificate_pem").none() = nb::none(),
        nb::arg("key_pem").none() = nb::none());

    m.def("close_peer_connection", [](int pc) { no_gil([=] { rtcClosePeerConnection(pc); }); });

    m.def("delete_peer_connection", [](int pc) {
        // Clear callbacks BEFORE delete — mirrors _core.py's teardown.
        // GIL is released for the entire teardown: the callback-clear
        // functions take libdatachannel's internal lock, and a worker
        // thread mid-callback into our dispatcher would otherwise
        // block on the GIL and deadlock us when rtcDeletePeerConnection
        // tries to join that worker.
        no_gil([=] {
            rtcSetLocalDescriptionCallback(pc, nullptr);
            rtcSetLocalCandidateCallback(pc, nullptr);
            rtcSetStateChangeCallback(pc, nullptr);
            rtcSetIceStateChangeCallback(pc, nullptr);
            rtcSetGatheringStateChangeCallback(pc, nullptr);
            rtcSetSignalingStateChangeCallback(pc, nullptr);
            rtcSetDataChannelCallback(pc, nullptr);
            rtcDeletePeerConnection(pc);
        });
    });

    bind_callback(m, "set_local_description_callback", rtcSetLocalDescriptionCallback,
                  tr_local_description, "rtcSetLocalDescriptionCallback");
    bind_callback(m, "set_local_candidate_callback", rtcSetLocalCandidateCallback,
                  tr_local_candidate, "rtcSetLocalCandidateCallback");
    bind_callback(m, "set_state_change_callback", rtcSetStateChangeCallback, tr_state_change,
                  "rtcSetStateChangeCallback");
    bind_callback(m, "set_ice_state_change_callback", rtcSetIceStateChangeCallback,
                  tr_ice_state_change, "rtcSetIceStateChangeCallback");
    bind_callback(m, "set_gathering_state_change_callback", rtcSetGatheringStateChangeCallback,
                  tr_gathering_state_change, "rtcSetGatheringStateChangeCallback");
    bind_callback(m, "set_signaling_state_change_callback", rtcSetSignalingStateChangeCallback,
                  tr_signaling_state_change, "rtcSetSignalingStateChangeCallback");
    bind_callback(m, "set_data_channel_callback", rtcSetDataChannelCallback, tr_data_channel,
                  "rtcSetDataChannelCallback");

    // ---- SDP plumbing ----------------------------------------------------

    m.def(
        "set_local_description",
        [](int pc, const nb::object &type) {
            std::string owned;
            const char *arg = nullptr;
            if (!type.is_none()) {
                owned = nb::cast<std::string>(type);
                arg = owned.c_str();
            }
            check(no_gil([&] { return rtcSetLocalDescription(pc, arg); }),
                  "rtcSetLocalDescription");
        },
        nb::arg("pc"), nb::arg("type") = nb::none());

    m.def("set_remote_description", [](int pc, const std::string &sdp, const std::string &type) {
        check(no_gil([&] { return rtcSetRemoteDescription(pc, sdp.c_str(), type.c_str()); }),
              "rtcSetRemoteDescription");
    });

    m.def(
        "add_remote_candidate",
        [](int pc, const std::string &candidate, const nb::object &mid) {
            std::string owned;
            const char *mid_arg = nullptr;
            if (!mid.is_none()) {
                owned = nb::cast<std::string>(mid);
                mid_arg = owned.c_str();
            }
            check(no_gil([&] { return rtcAddRemoteCandidate(pc, candidate.c_str(), mid_arg); }),
                  "rtcAddRemoteCandidate");
        },
        nb::arg("pc"), nb::arg("candidate"), nb::arg("mid") = nb::none());

    m.def("get_local_description",
          [](int pc) { return read_string(pc, rtcGetLocalDescription, "rtcGetLocalDescription"); });
    m.def("get_remote_description", [](int pc) {
        return read_string(pc, rtcGetRemoteDescription, "rtcGetRemoteDescription");
    });
    m.def("get_local_description_type", [](int pc) {
        return read_string(pc, rtcGetLocalDescriptionType, "rtcGetLocalDescriptionType");
    });
}

} // namespace aiolibdatachannel
