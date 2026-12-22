// SPDX-License-Identifier: MIT
#include "pico_bno085/driver/bno085.hpp"

#include "pico_bno085/pico_bno085.hpp"

// Check the header version in firmware and consumer builds, where the host
// version test does not run.
static_assert(pico_bno085::VERSION_MAJOR == PICO_BNO085_CMAKE_VERSION_MAJOR);
static_assert(pico_bno085::VERSION_MINOR == PICO_BNO085_CMAKE_VERSION_MINOR);
static_assert(pico_bno085::VERSION_PATCH == PICO_BNO085_CMAKE_VERSION_PATCH);

#include <array>
#include <cstdint>
#include <span>

#include "pico_logging/logging/logging.hpp"
#include "sh2/reports/sensor_id.hpp"
#include "sh2/sh2/command.hpp"
#include "sh2/sh2/feature.hpp"
#include "sh2/sh2/hal_transport.hpp"
#include "sh2/sh2/session.hpp"
#include "sh2/util/result.hpp"

namespace pico_bno085 {

using sh2::FeatureConfig;
using sh2::Sh2Error;
using sh2::reports::SensorId;

namespace {

// Guards, not datasheet figures: the documents give no maximum response time
// (TR-2).
constexpr std::uint8_t MAX_ATTEMPTS = 3;
constexpr std::uint64_t SILENCE_LIMIT_US = 2'000'000;
constexpr std::uint64_t REFUSAL_LIMIT_US =
    MAX_ATTEMPTS * BNO085_TRANSACTION_TIMEOUT_US;

constexpr bool runs(const FeatureConfig& config) {
    return config.report_interval_us != 0;
}

}  // namespace

Bno085::Bno085(sh2::IHalTransport& hal)
    : hal_(&hal), session_(hal, bno085_timing(), bno085_channels()) {
    session_.set_reset_sink(
        sh2::Session::ResetSink::bind<Bno085, &Bno085::on_hub_reset>(this));
    session_.set_diag_sink(
        sh2::Session::DiagSink::bind<Bno085, &Bno085::on_diag>(this));
    session_.set_feature_sink(
        sh2::Session::FeatureSink::bind<Bno085, &Bno085::on_feature>(this));
}

void Bno085::begin() {
    PICO_LOG_INFO << "bno085: begin";
    was_ready_ = false;
    pending_reset_ = false;
    hub_unresponsive_ = false;
    session_.begin();
}

void Bno085::service() {
    if (hub_unresponsive_) {
        return;
    }
    session_.service();
    const bool now_ready = session_.ready();
    // A reset can complete its handshake within one service() call, leaving
    // READY unchanged.
    if (now_ready && (!was_ready_ || pending_reset_)) {
        schedule_reapply(pending_reset_);
        // Refusals counted before READY do not start the refusal limit.
        writes_refused_ = false;
        write_errors_ = session_.counters().write_errors;
        if (pending_reset_) {
            ++recoveries_;
            pending_reset_ = false;
        }
    }
    was_ready_ = now_ready;
    if (now_ready && (!pump_requests() || !check_silence())) {
        fail_unresponsive();
    }
}

Result<Bno085::EnableState> Bno085::enable_sensor(
    SensorId sensor, const SensorOptions& options) {
    FeatureConfig config;
    config.sensor = sensor;
    config.flags = options.flags();
    config.change_sensitivity = options.change_sensitivity;
    config.report_interval_us = options.report_interval_us;
    config.batch_interval_us = options.batch_interval_us;
    return enable_sensor(config);
}

Result<Bno085::EnableState> Bno085::enable_sensor(const FeatureConfig& config) {
    Desired* slot = store_desired(config);
    if (slot == nullptr) {
        ++config_rejections_;
        // A new sensor at the cap evicts no active sensor (BR-1).
        return Error::UNSUPPORTED;
    }
    slot->attempts = 0;
    slot->request = RequestState::UNSENT;
    if (!session_.ready()) {
        return EnableState::DEFERRED;
    }
    const sh2::Result<void> sent = send_request(*slot);
    if (sent.ok()) {
        return EnableState::APPLIED;
    }
    // QUEUE_FULL and TABLE_FULL both map to NO_ROOM, but only QUEUE_FULL
    // is retryable here. The recorded configuration then reaches the hub after
    // the queue drains (BR-2).
    if (sent.error() == Sh2Error::QUEUE_FULL) {
        return EnableState::DEFERRED;
    }
    return from_sh2(sent.error());
}

Result<void> Bno085::disable_sensor(SensorId sensor) {
    FeatureConfig* slot = find_desired(sensor);
    if (slot == nullptr) {
        return Result<void>{};
    }
    if (session_.ready()) {
        FeatureConfig off = *slot;
        off.report_interval_us = 0;
        off.batch_interval_us = 0;
        const sh2::Result<void> sent = session_.set_feature(off);
        if (!sent.ok()) {
            // The desired entry stays available for a retry.
            return from_sh2(sent.error());
        }
    }
    erase_desired(sensor);
    return Result<void>{};
}

const FeatureConfig* Bno085::desired_config(SensorId sensor) const {
    const Desired* entry = desired_.find(sensor);
    return entry != nullptr ? &entry->config : nullptr;
}

FeatureConfig* Bno085::find_desired(SensorId sensor) {
    Desired* entry = desired_.find(sensor);
    return entry != nullptr ? &entry->config : nullptr;
}

Bno085::Desired* Bno085::store_desired(const FeatureConfig& config) {
    // try_emplace preserves an existing entry's request state and returns
    // nullptr for a new sensor at the cap (BR-1).
    Desired* entry = desired_.try_emplace(config.sensor);
    if (entry == nullptr) {
        return nullptr;
    }
    entry->config = config;
    return entry;
}

void Bno085::erase_desired(SensorId sensor) { desired_.erase(sensor); }

sh2::Result<void> Bno085::send_request(Desired& desired) {
    const sh2::Result<void> sent = session_.set_feature(desired.config);
    if (sent.ok()) {
        desired.request = RequestState::SENT;
        ++desired.attempts;
    }
    return sent;
}

bool Bno085::pump_requests() {
    const std::uint64_t now = hal_->now_us();
    bool answered = true;
    bool outstanding = false;
    desired_.for_each([&](SensorId sensor, Desired& desired) {
        if (desired.request == RequestState::QUERIED &&
            now - desired.queried_at_us >= BNO085_TRANSACTION_TIMEOUT_US) {
            if (desired.attempts >= MAX_ATTEMPTS) {
                PICO_LOG_ERROR << "bno085: sensor " << static_cast<int>(sensor)
                               << " not confirmed";
                answered = false;
                return DesiredMap::Visit::STOP;
            }
            desired.request = RequestState::UNSENT;
        }
        // A full queue refuses this entry and those after it, which can still
        // expire.
        if (desired.request == RequestState::UNSENT) {
            static_cast<void>(send_request(desired));
        }
        // A Set Feature that changes nothing can go unanswered (AR-3).
        if (desired.request == RequestState::SENT &&
            session_.get_feature(desired.config.sensor).ok()) {
            desired.request = RequestState::QUERIED;
            desired.queried_at_us = now;
        }
        outstanding = outstanding || desired.request != RequestState::CONFIRMED;
        return DesiredMap::Visit::CONTINUE;
    });
    // A request held back by a queue that never drains has no timeout running.
    const bool refused = writes_refused_too_long();
    return answered && !(outstanding && refused);
}

void Bno085::schedule_reapply(bool after_reset) {
    desired_.for_each([after_reset](SensorId, Desired& desired) {
        desired.request = RequestState::UNSENT;
        desired.attempts = 0;
        desired.after_reset = after_reset;
        return DesiredMap::Visit::CONTINUE;
    });
}

bool Bno085::writes_refused_too_long() {
    const std::uint32_t errors = session_.counters().write_errors;
    const std::uint32_t written = session_.counters().cargoes_out;
    const std::uint64_t now = hal_->now_us();
    if (written != cargoes_written_) {
        writes_refused_ = false;
    }
    if (errors != write_errors_ && !writes_refused_) {
        writes_refused_ = true;
        refused_at_us_ = now;
    }
    cargoes_written_ = written;
    write_errors_ = errors;
    return writes_refused_ && now - refused_at_us_ >= REFUSAL_LIMIT_US;
}

bool Bno085::check_silence() {
    const std::uint64_t now = hal_->now_us();
    const std::uint32_t cargoes = session_.counters().cargoes_in;
    const FeatureConfig* running = nullptr;
    desired_.for_each([&running](SensorId, Desired& desired) {
        if (!runs(desired.config)) {
            return DesiredMap::Visit::CONTINUE;
        }
        running = &desired.config;
        return DesiredMap::Visit::STOP;
    });
    // A hub with no sensor enabled has nothing to say.
    if (running == nullptr || cargoes != cargoes_heard_) {
        cargoes_heard_ = cargoes;
        heard_at_us_ = now;
        probes_ = 0;
        return true;
    }
    const bool due = probes_ == 0
                         ? now - heard_at_us_ >= SILENCE_LIMIT_US
                         : now - probed_at_us_ >= BNO085_TRANSACTION_TIMEOUT_US;
    if (!due) {
        return true;
    }
    if (probes_ >= MAX_ATTEMPTS) {
        return false;
    }
    // A refusal means the queue is full. A silent hub never drains it, so the
    // attempt counts either way.
    static_cast<void>(session_.get_feature(running->sensor));
    probed_at_us_ = now;
    ++probes_;
    return true;
}

void Bno085::fail_unresponsive() {
    PICO_LOG_ERROR << "bno085: stopped, hub held in reset until begin()";
    // Restarting the session asserts NRST, drops queued requests and leaves it
    // not READY, so commands are refused. service() then leaves it there.
    session_.begin();
    was_ready_ = false;
    hub_unresponsive_ = true;
}

Result<void> Bno085::tare_now(const TareOptions& options) {
    // P0 subcommand, P1 axes, P2 basis (1000-3625 §6.4.3.1).
    std::array<std::uint8_t, 3> params{
        0, static_cast<std::uint8_t>(options.axes),
        static_cast<std::uint8_t>(options.basis)};
    return from_sh2(
        session_.send_command_without_response(sh2::command::TARE, params));
}

Result<void> Bno085::persist_tare() {
    std::array<std::uint8_t, 1> params{1};
    return from_sh2(
        session_.send_command_without_response(sh2::command::TARE, params));
}

Result<void> Bno085::save_dcd() {
    return from_sh2(session_.send_command(sh2::command::SAVE_DCD));
}

Result<void> Bno085::configure_dynamic_calibration(
    const CalibrationOptions& options) {
    // P0 accel, P1 gyro, P2 mag, P3 subcommand (1000-3625 §6.4.6.1).
    std::array<std::uint8_t, 4> params{
        static_cast<std::uint8_t>(options.accel ? 1 : 0),
        static_cast<std::uint8_t>(options.gyro ? 1 : 0),
        static_cast<std::uint8_t>(options.mag ? 1 : 0),
        0,  // subcommand 0: configure
    };
    return from_sh2(
        session_.send_command(sh2::command::ME_CALIBRATION, params));
}

Result<void> Bno085::set_periodic_dcd(bool enable) {
    // 1000-3625 6.4.7.1, Figure 59: zero enables; one disables.
    std::array<std::uint8_t, 1> params{
        static_cast<std::uint8_t>(enable ? 0x00 : 0x01)};
    return from_sh2(session_.send_command_without_response(
        sh2::command::PERIODIC_DCD, params));
}

Result<void> Bno085::clear_dcd_and_reset() {
    return from_sh2(session_.send_command_without_response(
        sh2::command::CLEAR_DCD_AND_RESET));
}

Result<void> Bno085::request_oscillator_type() {
    return from_sh2(session_.send_command(sh2::command::OSCILLATOR_TYPE));
}

Result<void> Bno085::report_errors(std::uint8_t severity) {
    std::array<std::uint8_t, 1> params{severity};
    return from_sh2(session_.send_command(sh2::command::REPORT_ERRORS, params));
}

Result<void> Bno085::send_command(std::uint8_t command,
                                  std::span<const std::uint8_t> params) {
    return from_sh2(session_.send_command(command, params));
}

Stats Bno085::stats() const {
    Stats stats;
    stats.hub_resets = hub_resets_;
    stats.recoveries = recoveries_;
    stats.sensors_reenabled = sensors_reenabled_;
    stats.config_rejections = config_rejections_;
    stats.enabled_sensors = static_cast<std::uint8_t>(desired_.size());
    stats.diag_events = diag_events_;
    return stats;
}

void Bno085::on_hub_reset() {
    ++hub_resets_;
    pending_reset_ = true;
    PICO_LOG_WARN << "bno085: hub reset; re-enabling sensors on recovery";
}

void Bno085::on_feature(const FeatureConfig& granted) {
    Desired* desired = desired_.find(granted.sensor);
    // The granted interval can differ from the request (1000-3927 §5.2.2), so
    // only whether the sensor runs is compared.
    if (desired == nullptr || desired->request == RequestState::UNSENT ||
        runs(granted) != runs(desired->config)) {
        return;
    }
    desired->request = RequestState::CONFIRMED;
    if (desired->after_reset) {
        desired->after_reset = false;
        ++sensors_reenabled_;
    }
}

void Bno085::on_diag(sh2::DiagEvent event) {
    ++diag_events_;
    // A diagnostic storm must not delay service() enough to miss a deadline.
    const auto kind = static_cast<std::uint8_t>(event);
    const std::uint32_t bit = 1U << (kind % 32U);
    if ((diag_logged_kinds_ & bit) != 0) {
        return;
    }
    diag_logged_kinds_ |= bit;
    PICO_LOG_WARN << "bno085: diag event " << static_cast<int>(kind)
                  << " (further events of this kind are counted only)";
}

}  // namespace pico_bno085
