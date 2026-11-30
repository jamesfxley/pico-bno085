# SPDX-License-Identifier: MIT
"""A hub reset during a run, as a board printed it.

`hub-reset-excerpt.txt` holds one bench `run` in which the hub reset and the
driver re-enabled the sensors: the gyro-integrated rotation vector streams
alone until the restart, then all six sensors resume. Its two firmware log
lines contain terminal escape bytes. `tests/data/README.md` says where the
file came from.
"""

from pathlib import Path

from pico_gui_bno085.model import Model
from pico_gui_bno085.monitor import Monitor
from pico_gui_bno085.protocol import CalibrationStatus, Reply

DATA = Path(__file__).resolve().parent.parent / "data"
LINES = (DATA / "hub-reset-excerpt.txt").read_text(encoding="ascii").splitlines()
READY = LINES.index("# ready")
GIRV = 0x2A
RESUMED = (0x01, 0x02, 0x03, 0x05, 0x08, GIRV)
# The `# done` line's own count of the events the run delivered.
DONE_EVENTS = 493


def monitor_of(lines: list[str]) -> Monitor:
    monitor = Monitor()
    for line in lines:
        monitor.on_line(line, 0.0)
    return monitor


def test_the_two_log_lines_with_escape_bytes_are_refused_not_fatal() -> None:
    escaped = [line for line in LINES if "\x1b" in line]
    assert len(escaped) == 2
    snapshot = monitor_of(LINES).snapshot()
    assert snapshot.rejected == 2
    # Nothing else is refused: every other line is a protocol line.
    assert snapshot.replies == 4


def test_only_the_gyro_integrated_vector_streams_before_the_restart() -> None:
    snapshot = monitor_of(LINES[:READY]).snapshot()
    assert [stats.sensor for stats in snapshot.sensors] == [GIRV]
    assert snapshot.sensors[0].figures.count == 450


def test_the_restart_is_seen_and_the_sensors_resume() -> None:
    snapshot = monitor_of(LINES).snapshot()
    ready = [line for line in LINES if line == "# ready"]
    assert len(ready) == 1
    assert [stats.sensor for stats in snapshot.sensors] == sorted(RESUMED)
    after = monitor_of([LINES[0], *LINES[READY:]]).snapshot()
    assert sorted(stats.sensor for stats in after.sensors) == sorted(RESUMED)
    last = snapshot.last_reply
    assert isinstance(last, Reply)
    assert last.word == "done"


def test_the_figures_stay_consistent_across_the_restart() -> None:
    snapshot = monitor_of(LINES).snapshot()
    counts = {stats.sensor: stats.figures.count for stats in snapshot.sensors}
    assert counts == {1: 16, 2: 4, 3: 11, 5: 4, 8: 4, GIRV: 454}
    # The run's own done line counts every event it delivered.
    assert sum(counts.values()) == DONE_EVENTS
    for stats in snapshot.sensors:
        figures = stats.figures
        assert figures.missing == 0, stats.sensor
        assert figures.repeats == 0, stats.sensor
        assert figures.clock_faults == 0, stats.sensor
        assert figures.timestamps.monotonic, stats.sensor
        assert figures.rate_hz > 0.0, stats.sensor


def test_the_restart_clears_a_calibration_status_read_earlier() -> None:
    model = Model()
    model.feed(
        CalibrationStatus(0, 1, 1, 1, 0, 0),
        "# cal status=0 accel=1 gyro=1 mag=1 planar=0 table=0",
    )
    monitor = Monitor(model)
    for line in LINES:
        monitor.on_line(line, 0.0)
    assert monitor.snapshot().calibration is None
