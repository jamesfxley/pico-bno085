// SPDX-License-Identifier: MIT

// A hub that does not act on a request, or stops answering, must not leave the
// driver READY with no reports (AR-3, AR-7).

#include <gtest/gtest.h>

#include <algorithm>
#include <array>
#include <cstddef>
#include <cstdint>
#include <deque>
#include <map>
#include <optional>
#include <span>
#include <vector>

#include "pico_bno085/driver/bno085.hpp"
#include "sh2/reports/decoders.hpp"
#include "sh2/reports/sensor_event.hpp"
#include "sh2/reports/sensor_id.hpp"
#include "sh2/sh2/feature.hpp"
#include "sh2/sh2/hal_transport.hpp"
#include "sh2/sh2/profile.hpp"
#include "sh2/sh2/session.hpp"
#include "sh2/sh2/startup_phase.hpp"
#include "sh2/testing/frame_builder.hpp"
#include "sh2/util/result.hpp"

namespace pico_bno085 {
namespace {

using sh2::reports::SensorId;

constexpr std::uint64_t TICK_US = 1'000;
constexpr std::uint64_t BOOT_US = 94'000;
constexpr std::uint64_t WAKE_TIMEOUT_US = 3'000;
constexpr std::uint32_t INTERVAL_US = 10'000;
constexpr int ONE_SECOND = 1'000;
constexpr int ONE_MINUTE = 60'000;

constexpr std::uint64_t MS = 1'000;
// The driver keeps the low 32 bits of the clock.
constexpr std::uint64_t CLOCK_WRAP_US = std::uint64_t{1} << 32U;

double ms_between(std::uint64_t from_us, std::uint64_t to_us) {
    return static_cast<double>(to_us - from_us) / 1'000.0;
}

// A hub that boots, answers feature requests and streams. FakeHub only replays
// a script, so it cannot answer what the driver sends. It answers a Set Feature
// only when the sensor's operating mode changes, the least that 1000-3927
// §1.3.5 promises, and it answers every Get Feature Request (1000-3625 §6.5.3).
class HubModel final : public sh2::IHalTransport {
   public:
    // Restart as after a spontaneous reset: configuration and queue are lost.
    void restart() {
        outbound_.clear();
        sensors_.clear();
        sequence_.fill(0);
        boot_at_us_ = now_us_ + BOOT_US;
    }

    // Accept this many Set Features on the bus and act on none of them.
    void ignore_set_features(int count) { ignored_set_features_ = count; }

    // Act on the next requests but lose this many answers.
    void lose_answers(int count) { lost_answers_ = count; }

    // Refuse writes while still reporting.
    void refuse_writes() { refusing_ = true; }

    void accept_writes() { refusing_ = false; }

    // Accept writes and send nothing.
    void mute() { muted_ = true; }

    // Leave the bus: HINTN stays high and WAKE goes unacknowledged.
    void go_silent() { muted_ = refusing_ = true; }

    void recover() { muted_ = refusing_ = false; }

    // Report nothing, as an on-change sensor at rest does (1000-3625 §5.5).
    void hold_still() { still_ = true; }

    // Run sensors at this interval instead of the one asked for.
    void grant(std::uint32_t interval_us) { granted_us_ = interval_us; }

    // When each Set Feature and each Get Feature Request was accepted.
    [[nodiscard]] const std::vector<std::uint64_t>& set_features() const {
        return set_features_;
    }

    [[nodiscard]] const std::vector<std::uint64_t>& get_features() const {
        return get_features_;
    }

    [[nodiscard]] std::uint32_t interval_us(SensorId sensor) const {
        const auto found = sensors_.find(static_cast<std::uint8_t>(sensor));
        return found == sensors_.end() ? 0 : found->second.interval_us;
    }

    [[nodiscard]] bool held_in_reset() const { return reset_asserted_; }

    void tick(std::uint64_t elapsed_us) {
        now_us_ += elapsed_us;
        if (boot_at_us_.has_value() && now_us_ >= *boot_at_us_) {
            boot_at_us_.reset();
            send(0, sh2::testing::advertisement());
            send(1, sh2::testing::reset_complete());
            send(2, sh2::testing::initialize_response());
        }
        for (auto& [id, sensor] : sensors_) {
            if (sensor.interval_us == 0 || now_us_ < sensor.next_us || still_) {
                continue;
            }
            sensor.next_us = now_us_ + sensor.interval_us;
            // Timebase reference, then the largest report the tests enable, a
            // rotation vector (1000-3625 §7.2.1, §6.5.18).
            std::vector<std::uint8_t> report(
                id == static_cast<std::uint8_t>(SensorId::ROTATION_VECTOR) ? 19
                                                                           : 17,
                0);
            report[0] = 0xFB;
            report[5] = id;
            send(3, report);
        }
    }

    bool data_ready() override { return !outbound_.empty(); }

    sh2::Result<sh2::ReceivedTransfer> read_transfer(
        std::span<std::uint8_t> dst) override {
        std::vector<std::uint8_t> next(4, 0);
        if (!outbound_.empty()) {
            next = outbound_.front();
            outbound_.pop_front();
        }
        std::ranges::copy(next, dst.begin());
        return sh2::ReceivedTransfer{.length = next.size(),
                                     .intn_edge_us = now_us_};
    }

    sh2::Result<void> write_transfer(
        std::span<const std::uint8_t> frame) override {
        if (refusing_ || boot_at_us_.has_value()) {
            now_us_ += WAKE_TIMEOUT_US;
            return sh2::Sh2Error::TIMEOUT;
        }
        const std::span<const std::uint8_t> payload = frame.subspan(4);
        if (payload[0] == sh2::GET_FEATURE_REQUEST) {
            get_features_.push_back(now_us_);
            answer(payload[1]);
        } else if (payload[0] == sh2::SET_FEATURE_COMMAND) {
            set_features_.push_back(now_us_);
            if (ignored_set_features_ > 0) {
                --ignored_set_features_;
                return {};
            }
            const std::uint32_t interval_us = granted_us_.value_or(
                sh2::parse_feature_response(
                    payload.first<sh2::FEATURE_REPORT_SIZE>())
                    .report_interval_us);
            Sensor& sensor = sensors_[payload[1]];
            if (sensor.interval_us != interval_us) {
                sensor = {.interval_us = interval_us,
                          .next_us = now_us_ + interval_us};
                answer(payload[1]);
            }
        }
        return {};
    }

    std::uint64_t now_us() override { return now_us_; }

    void set_reset(bool asserted) override {
        if (reset_asserted_ && !asserted) {
            restart();
        }
        reset_asserted_ = asserted;
    }

   private:
    struct Sensor {
        std::uint32_t interval_us = 0;
        std::uint64_t next_us = 0;
    };

    void answer(std::uint8_t sensor) {
        if (lost_answers_ > 0) {
            --lost_answers_;
            return;
        }
        send(2, sh2::testing::feature_response(sensor,
                                               sensors_[sensor].interval_us));
    }

    void send(std::uint8_t channel, std::span<const std::uint8_t> payload) {
        if (muted_) {
            return;
        }
        outbound_.push_back(
            sh2::testing::frame(channel, sequence_.at(channel)++, payload));
    }

    std::deque<std::vector<std::uint8_t>> outbound_;
    std::map<std::uint8_t, Sensor> sensors_;
    std::vector<std::uint64_t> set_features_;
    std::vector<std::uint64_t> get_features_;
    std::array<std::uint8_t, 6> sequence_{};
    std::optional<std::uint64_t> boot_at_us_;
    std::optional<std::uint32_t> granted_us_;
    std::uint64_t now_us_ = 0;
    int ignored_set_features_ = 0;
    int lost_answers_ = 0;
    bool refusing_ = false;
    bool muted_ = false;
    bool still_ = false;
    bool reset_asserted_ = false;
};

class HubSilence : public ::testing::Test {
   protected:
    HubSilence() {
        driver().set_event_sink(
            sh2::reports::EventSink::bind<HubSilence, &HubSilence::on_event>(
                this));
    }

    // Stream before the hub resets by itself.
    void SetUp() override {
        driver().begin();
        ASSERT_TRUE(driver()
                        .enable_sensor(SensorId::GAME_ROTATION_VECTOR,
                                       {.report_interval_us = INTERVAL_US})
                        .ok());
        run(ONE_SECOND);
        ASSERT_TRUE(driver().ready());
        ASSERT_GT(reports_, 0);
        hub().restart();
    }

    void run(int ticks) {
        for (int i = 0; i < ticks; ++i) {
            hub().tick(TICK_US);
            driver().service();
        }
    }

    // Service until the reset has been recovered from; false after a second.
    bool run_until_recovered() {
        for (int i = 0; i < ONE_SECOND; ++i) {
            if (driver().stats().recoveries == 1) {
                return true;
            }
            run(1);
        }
        return false;
    }

    // Service until a fault and return when it came; zero if none in 10 s.
    std::uint64_t time_of_fault() {
        for (int i = 0; i < 10 * ONE_SECOND; ++i) {
            if (driver().faulted()) {
                return hub().now_us();
            }
            run(1);
        }
        return 0;
    }

    void enable(SensorId sensor, std::uint32_t interval_us) {
        ASSERT_TRUE(
            driver()
                .enable_sensor(sensor, {.report_interval_us = interval_us})
                .ok());
    }

    // Advance a streaming hub to this long before the driver's clock wraps.
    void approach_clock_wrap(std::uint64_t before_us) {
        run(ONE_SECOND);
        hub().tick(CLOCK_WRAP_US - before_us - hub().now_us());
        driver().service();
        ASSERT_TRUE(driver().ready());
    }

    bool reports_flow() {
        const int before = reports_;
        run(ONE_SECOND);
        return reports_ > before;
    }

    HubModel& hub() { return hub_; }

    Bno085& driver() { return driver_; }

   private:
    void on_event(const sh2::reports::SensorEvent& /*event*/) { ++reports_; }

    // Declared before the driver, which keeps a reference to it.
    HubModel hub_;
    Bno085 driver_{hub_};
    int reports_ = 0;
};

TEST_F(HubSilence, ReportsResumeWhenTheHubActsOnTheRequest) {
    const std::size_t sent = hub().set_features().size();
    run(ONE_MINUTE);
    EXPECT_TRUE(driver().ready());
    EXPECT_TRUE(reports_flow());
    EXPECT_EQ(driver().stats().hub_resets, 1U);
    EXPECT_EQ(driver().stats().sensors_reenabled, 1U);
    EXPECT_EQ(hub().set_features().size(), sent + 1);
    EXPECT_EQ(hub().get_features().size(), sent + 1);
}

TEST_F(HubSilence, ReportsResumeAfterTheHubIgnoresOneRequest) {
    hub().ignore_set_features(1);
    run(ONE_MINUTE);
    EXPECT_TRUE(driver().ready());
    EXPECT_TRUE(reports_flow());
}

TEST_F(HubSilence, AHubSilentBeforeTheRequestDoesNotLeaveTheDriverReady) {
    ASSERT_TRUE(run_until_recovered());
    hub().go_silent();
    run(ONE_MINUTE);
    EXPECT_FALSE(driver().ready());
}

TEST_F(HubSilence, AHubSilentAfterConfirmingDoesNotLeaveTheDriverReady) {
    run(ONE_SECOND);
    ASSERT_EQ(driver().stats().sensors_reenabled, 1U);
    hub().go_silent();
    run(ONE_MINUTE);
    EXPECT_FALSE(driver().ready());
}

// A Set Feature that changes nothing can go unanswered (AR-3).
TEST_F(HubSilence, RepeatingAConfigurationDoesNotFault) {
    run(ONE_SECOND);
    const std::size_t sent = hub().set_features().size();
    enable(SensorId::GAME_ROTATION_VECTOR, INTERVAL_US);
    run(5 * ONE_SECOND);
    EXPECT_TRUE(driver().ready());
    EXPECT_TRUE(reports_flow());
    EXPECT_EQ(hub().set_features().size(), sent + 1);
}

// The hub acted on the request, so a second Set Feature changes nothing and
// only the Get Feature Request after it is answered (AR-3).
TEST_F(HubSilence, ALostAnswerIsRecovered) {
    hub().lose_answers(2);
    run(2 * ONE_SECOND);
    EXPECT_TRUE(driver().ready());
    EXPECT_TRUE(reports_flow());
    EXPECT_EQ(driver().stats().sensors_reenabled, 1U);
}

// A desired interval of zero is confirmed by a sensor that is off (AR-3).
TEST_F(HubSilence, AZeroIntervalIsConfirmedAndNotProbed) {
    run(ONE_SECOND);
    enable(SensorId::GAME_ROTATION_VECTOR, 0);
    run(ONE_SECOND);
    hub().restart();
    run(ONE_SECOND);
    EXPECT_EQ(driver().stats().sensors_reenabled, 2U);
    const std::size_t asked = hub().get_features().size();
    run(ONE_MINUTE);
    EXPECT_TRUE(driver().ready());
    EXPECT_EQ(hub().get_features().size(), asked);
}

// The last attempt still recovers; one ignored request more does not (AR-3).
TEST_F(HubSilence, TheThirdAttemptIsTheLast) {
    const std::size_t sent = hub().set_features().size();
    hub().ignore_set_features(2);
    run(2 * ONE_SECOND);
    EXPECT_TRUE(driver().ready());
    EXPECT_TRUE(reports_flow());
    EXPECT_EQ(hub().set_features().size(), sent + 3);
    EXPECT_EQ(driver().stats().sensors_reenabled, 1U);

    hub().restart();
    hub().ignore_set_features(3);
    run(2 * ONE_SECOND);
    EXPECT_TRUE(driver().faulted());
    EXPECT_EQ(hub().set_features().size(), sent + 6);
    EXPECT_EQ(driver().stats().sensors_reenabled, 1U);
}

// Each of three attempts has 500 ms (TR-2).
TEST_F(HubSilence, AnUnconfirmedRequestFaultsAfterItsLastTimeout) {
    hub().ignore_set_features(3);
    const std::size_t first = hub().set_features().size();
    const std::uint64_t fault = time_of_fault();
    const auto& sent = hub().set_features();
    ASSERT_EQ(sent.size(), first + 3);
    EXPECT_NEAR(ms_between(sent.at(first), sent.at(first + 1)), 500, 5);
    EXPECT_NEAR(ms_between(sent.at(first + 1), sent.at(first + 2)), 500, 5);
    EXPECT_NEAR(ms_between(sent.at(first + 2), fault), 500, 5);
}

TEST_F(HubSilence, AFaultStopsTheDriverUntilBegin) {
    hub().ignore_set_features(3);
    run(2 * ONE_SECOND);
    ASSERT_TRUE(driver().faulted());
    EXPECT_EQ(driver().fault(), Error::TIMEOUT);
    EXPECT_EQ(driver().state(), sh2::SessionState::FAULTED);
    EXPECT_EQ(driver().startup_phase(), sh2::StartupPhase::COMPLETE);
    EXPECT_EQ(driver().save_dcd().error(), Error::NOT_READY);
    EXPECT_EQ(driver().reset().error(), Error::NOT_READY);
    EXPECT_FALSE(reports_flow());
    EXPECT_TRUE(hub().held_in_reset());

    driver().begin();
    EXPECT_FALSE(driver().faulted());
    run(ONE_SECOND);
    EXPECT_TRUE(driver().ready());
    EXPECT_TRUE(reports_flow());
}

// Startup requests are checked too, and are not re-enables (AR-3, OR-1).
TEST_F(HubSilence, ARequestIgnoredAtStartupIsSentAgain) {
    driver().begin();
    hub().ignore_set_features(1);
    run(2 * ONE_SECOND);
    EXPECT_TRUE(driver().ready());
    EXPECT_TRUE(reports_flow());
    EXPECT_EQ(driver().stats().sensors_reenabled, 0U);
}

// A request made while READY is checked like any other, with its own attempts,
// and is not a re-enable (AR-3, OR-1).
TEST_F(HubSilence, ARequestIgnoredWhileReadyIsSentAgain) {
    run(ONE_SECOND);
    for (int i = 0; i < 4; ++i) {
        enable(SensorId::ROTATION_VECTOR, INTERVAL_US);
        run(100);
    }
    ASSERT_TRUE(driver().disable_sensor(SensorId::ROTATION_VECTOR).ok());
    run(100);
    hub().ignore_set_features(1);
    enable(SensorId::ROTATION_VECTOR, INTERVAL_US);
    run(ONE_SECOND);
    EXPECT_TRUE(driver().ready());
    EXPECT_EQ(hub().interval_us(SensorId::ROTATION_VECTOR), INTERVAL_US);
    EXPECT_EQ(driver().stats().sensors_reenabled, 1U);
}

// Changing a confirmed sensor while the queue is full still reaches the hub,
// with all its attempts (BR-2, AR-3).
TEST_F(HubSilence, AChangeDeferredByAFullQueueReachesTheHub) {
    // Confirmed on the third attempt.
    hub().ignore_set_features(2);
    run(2 * ONE_SECOND);
    ASSERT_EQ(driver().stats().sensors_reenabled, 1U);
    while (driver().flush(SensorId::GAME_ROTATION_VECTOR).ok()) {
    }
    const auto deferred =
        driver().enable_sensor(SensorId::GAME_ROTATION_VECTOR,
                               {.report_interval_us = 2 * INTERVAL_US});
    ASSERT_TRUE(deferred.ok());
    EXPECT_EQ(deferred.value(), Bno085::EnableState::DEFERRED);
    hub().lose_answers(2);
    run(ONE_SECOND);
    EXPECT_TRUE(driver().ready());
    EXPECT_EQ(hub().interval_us(SensorId::GAME_ROTATION_VECTOR),
              2 * INTERVAL_US);
}

// An answer already on its way when a change is deferred does not confirm the
// change, which would then never be sent (AR-3).
TEST_F(HubSilence, AnEarlierAnswerDoesNotConfirmADeferredChange) {
    hub().hold_still();
    run(ONE_SECOND);
    const std::size_t asked = hub().get_features().size();
    for (int i = 0; i < 3 * ONE_SECOND && hub().get_features().size() == asked;
         ++i) {
        run(1);
    }
    // The hub has accepted a probe and its answer is unread.
    ASSERT_EQ(hub().get_features().size(), asked + 1);
    while (driver().flush(SensorId::GAME_ROTATION_VECTOR).ok()) {
    }
    enable(SensorId::GAME_ROTATION_VECTOR, 2 * INTERVAL_US);
    run(ONE_SECOND);
    EXPECT_EQ(hub().interval_us(SensorId::GAME_ROTATION_VECTOR),
              2 * INTERVAL_US);
}

// An attempt is timed from its Get Feature Request, not from the Set Feature
// that waits in the queue before it (TR-2).
TEST_F(HubSilence, TimeSpentInTheQueueDoesNotUseUpAnAttempt) {
    run(ONE_SECOND);
    const std::size_t sent = hub().set_features().size();
    hub().refuse_writes();
    for (std::size_t i = 0; i + 1 < sh2::ActiveProfile::TX_QUEUE_DEPTH; ++i) {
        ASSERT_TRUE(driver().flush(SensorId::GAME_ROTATION_VECTOR).ok());
    }
    // The last free slot takes the Set Feature and leaves none for the query.
    enable(SensorId::GAME_ROTATION_VECTOR, INTERVAL_US);
    run(200);
    hub().accept_writes();
    run(ONE_SECOND);
    EXPECT_TRUE(driver().ready());
    EXPECT_EQ(hub().set_features().size(), sent + 1);
}

// The hub may grant another interval, but zero means the sensor is off.
TEST_F(HubSilence, AnyRunningIntervalConfirmsTheRequest) {
    hub().grant(2 * INTERVAL_US);
    run(2 * ONE_SECOND);
    EXPECT_TRUE(driver().ready());
    EXPECT_EQ(driver().stats().sensors_reenabled, 1U);

    hub().grant(0);
    hub().restart();
    run(2 * ONE_SECOND);
    EXPECT_TRUE(driver().faulted());
    EXPECT_EQ(driver().stats().sensors_reenabled, 1U);
}

// More sensors than the queue holds are all confirmed, at the slowest service
// rate the driver supports (AR-3, TR-2).
TEST_F(HubSilence, AFullTableIsConfirmedAtTheSlowestServiceRate) {
    run(ONE_SECOND);
    for (std::size_t i = driver().enabled_count(); i < MAX_ENABLED_SENSORS;
         ++i) {
        // The model streams what it is asked to; these stay quiet for longer
        // than the test.
        enable(static_cast<SensorId>(0x10 + i), 60 * 1'000 * 1'000);
    }
    hub().restart();
    for (int i = 0; i < 200; ++i) {
        hub().tick(50 * MS);
        driver().service();
        ASSERT_FALSE(driver().faulted()) << "after " << i << " calls";
    }
    // One was counted before the table was filled.
    EXPECT_EQ(driver().stats().sensors_reenabled, 1 + MAX_ENABLED_SENSORS);
}

// One sensor's lost request is noticed while the others stream (AR-3).
TEST_F(HubSilence, OneUnconfirmedSensorAmongSeveralFaults) {
    enable(SensorId::ROTATION_VECTOR, INTERVAL_US);
    run(ONE_SECOND);
    ASSERT_EQ(driver().stats().sensors_reenabled, 2U);
    hub().ignore_set_features(3);
    enable(SensorId::GRAVITY, INTERVAL_US);
    run(1'400);
    EXPECT_TRUE(driver().ready());
    run(200);
    EXPECT_TRUE(driver().faulted());
}

// A sensor at rest is not a silent hub: the hub answers each probe (AR-7).
TEST_F(HubSilence, AQuietSensorOnAnAnsweringHubDoesNotFault) {
    hub().hold_still();
    run(ONE_SECOND);
    const std::size_t asked = hub().get_features().size();
    run(ONE_MINUTE);
    EXPECT_TRUE(driver().ready());
    EXPECT_FALSE(driver().faulted());
    EXPECT_GE(hub().get_features().size(), asked + 28);
    EXPECT_LE(hub().get_features().size(), asked + 30);
}

// Silence is allowed 2 s, then three probes of 500 ms each (TR-2). The first
// desired entry is off, so a later one is probed (AR-7).
TEST_F(HubSilence, ASilentHubFaultsAfterItsLastProbe) {
    enable(SensorId::ROTATION_VECTOR, INTERVAL_US);
    enable(SensorId::GAME_ROTATION_VECTOR, 0);
    run(ONE_SECOND);
    hub().mute();
    const std::size_t first = hub().get_features().size();
    const std::uint64_t muted = hub().now_us();
    const std::uint64_t fault = time_of_fault();
    const auto& asked = hub().get_features();
    ASSERT_EQ(asked.size(), first + 3);
    // The last report can precede the silence by one interval.
    EXPECT_NEAR(ms_between(muted, asked.at(first)), 1'995, 10);
    EXPECT_NEAR(ms_between(asked.at(first), asked.at(first + 1)), 500, 5);
    EXPECT_NEAR(ms_between(asked.at(first + 1), asked.at(first + 2)), 500, 5);
    EXPECT_NEAR(ms_between(asked.at(first + 2), fault), 500, 5);
}

// Commands that fill the queue cannot hide the silence (AR-7).
TEST_F(HubSilence, AFullQueueDoesNotHideASilentHub) {
    run(ONE_SECOND);
    ASSERT_TRUE(driver().ready());
    hub().go_silent();
    while (driver().flush(SensorId::GAME_ROTATION_VECTOR).ok()) {
    }
    run(4 * ONE_SECOND);
    EXPECT_TRUE(driver().faulted());
}

// Requests behind a queue that never drains time out as others do, even while
// a sensor streams (AR-7).
TEST_F(HubSilence, RefusedWritesFaultAnOutstandingRequest) {
    run(ONE_SECOND);
    hub().refuse_writes();
    const std::uint64_t refused = hub().now_us();
    while (driver().flush(SensorId::GAME_ROTATION_VECTOR).ok()) {
    }
    enable(SensorId::ROTATION_VECTOR, INTERVAL_US);
    EXPECT_NEAR(ms_between(refused, time_of_fault()), 1'500, 10);
}

// Refused commands alone are reported by write_errors, not a fault (AR-7).
TEST_F(HubSilence, RefusedWritesWithNoRequestOutstandingDoNotFault) {
    run(ONE_SECOND);
    hub().refuse_writes();
    ASSERT_TRUE(driver().flush(SensorId::GAME_ROTATION_VECTOR).ok());
    EXPECT_EQ(time_of_fault(), 0U);
    EXPECT_GT(driver().counters().write_errors, 0U);
}

// Refusals that have ended, by an accepted write or a reset, do not count
// against a later request (AR-7).
TEST_F(HubSilence, EndedRefusalsDoNotFaultALaterRequest) {
    for (const bool by_reset : {false, true}) {
        run(ONE_SECOND);
        hub().refuse_writes();
        ASSERT_TRUE(driver().flush(SensorId::GAME_ROTATION_VECTOR).ok());
        run(ONE_SECOND);
        if (by_reset) {
            hub().restart();
        }
        hub().accept_writes();
        run(2 * ONE_SECOND);
        enable(SensorId::ROTATION_VECTOR, INTERVAL_US);
        run(ONE_SECOND);
        EXPECT_TRUE(driver().ready()) << "by_reset=" << by_reset;
        EXPECT_TRUE(reports_flow());
    }
}

// Writes refused while a startup fails do not count after the next one (AR-7).
TEST_F(HubSilence, RefusalsBeforeReadyDoNotFaultALaterRequest) {
    run(ONE_SECOND);
    ASSERT_TRUE(driver().disable_sensor(SensorId::GAME_ROTATION_VECTOR).ok());
    run(ONE_SECOND);
    driver().begin();
    hub().go_silent();
    ASSERT_TRUE(driver().reset().ok());
    run(2 * ONE_SECOND);
    ASSERT_TRUE(driver().faulted());
    ASSERT_GT(driver().counters().write_errors, 0U);

    hub().recover();
    driver().begin();
    run(5 * ONE_SECOND);
    ASSERT_TRUE(driver().ready());
    hub().refuse_writes();
    enable(SensorId::ROTATION_VECTOR, INTERVAL_US);
    run(10);
    EXPECT_FALSE(driver().faulted());
    hub().accept_writes();
    run(ONE_SECOND);
    EXPECT_TRUE(driver().ready());
    EXPECT_TRUE(hub().interval_us(SensorId::ROTATION_VECTOR) != 0);
}

TEST_F(HubSilence, AHubWithNoSensorEnabledIsNotProbed) {
    run(ONE_SECOND);
    ASSERT_TRUE(driver().disable_sensor(SensorId::GAME_ROTATION_VECTOR).ok());
    run(ONE_SECOND);
    const std::size_t asked = hub().get_features().size();
    hub().mute();
    run(ONE_MINUTE);
    EXPECT_TRUE(driver().ready());
    EXPECT_EQ(hub().get_features().size(), asked);
}

// The limits of TR-2 hold for waits that span the clock's wrap, about every
// 71 minutes.
TEST_F(HubSilence, TheClockWrapDoesNotChangeTheSilenceLimit) {
    approach_clock_wrap(1'000 * MS);
    hub().mute();
    const std::uint64_t muted = hub().now_us();
    EXPECT_NEAR(ms_between(muted, time_of_fault()), 3'495, 15);
}

TEST_F(HubSilence, TheClockWrapDoesNotChangeTheRequestTimeout) {
    approach_clock_wrap(250 * MS);
    hub().ignore_set_features(3);
    const std::uint64_t asked = hub().now_us();
    enable(SensorId::ROTATION_VECTOR, INTERVAL_US);
    EXPECT_NEAR(ms_between(asked, time_of_fault()), 1'500, 15);
}

TEST_F(HubSilence, TheClockWrapDoesNotChangeTheRefusalLimit) {
    approach_clock_wrap(750 * MS);
    hub().refuse_writes();
    const std::uint64_t refused = hub().now_us();
    while (driver().flush(SensorId::GAME_ROTATION_VECTOR).ok()) {
    }
    enable(SensorId::ROTATION_VECTOR, INTERVAL_US);
    EXPECT_NEAR(ms_between(refused, time_of_fault()), 1'500, 15);
}

}  // namespace
}  // namespace pico_bno085
