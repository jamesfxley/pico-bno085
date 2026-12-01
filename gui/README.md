# BNO085 GUI

A browser view of the BNO085 bench stream that also drives the bench: it
enables sensors, tares and calibrates the hub, and records what it receives.
The server runs in the dev container. The browser runs on the host and
reaches the server through VS Code port forwarding.

This directory is a self-contained Python project with its own lock file. It
holds two packages:

- `pico_gui`, the generic core: transports, line framing, command lines,
  recording, replay and the shared shell. It imports no device package.
- `pico_gui_bno085`, the BNO085 device package: the protocol parser, the
  stream figures, the controller, the panels and the launcher. It imports
  `pico_gui` only.

The parser follows requirements LP-1 to LP-8 of the library's technical
specification, section 8.

## Requirements

- Python 3.11 or newer, tested on 3.11 and 3.14.
- [uv](https://docs.astral.sh/uv/), which installs from `uv.lock`.

Install and run from this directory. `--locked` refuses a lock that does not
match `pyproject.toml`.

```sh
uv sync --locked
```

## Run

Replay a recording, with no board:

```sh
uv run --locked python -m pico_gui_bno085 --replay tests/data/session.txt
```

Drive a board. The device proxy must be running on Windows (see the family's
device guide), and the board must be on its host allow-list.

```sh
uv run --locked python -m pico_gui_bno085 --serial BOARD-SERIAL --bus spi
```

| Option | Meaning |
|---|---|
| `--serial S` | Open the board with serial number `S`. |
| `--bus B` | The bus the hub sits on, `i2c` or `spi`. Required with `--serial`, and refused with `--replay`. |
| `--replay FILE` | Replay a recording instead. Exactly one of the two sources is needed. |
| `--device-port P` | The board's serial port, if it has several. Not with `--replay`. |
| `--record FILE` | Write each received line to a new file. A file that exists is refused, the `--replay` file included, with a message and exit status 2 before anything is opened; a recording is never overwritten. |
| `--record-dir DIR` | Directory the record button writes generated files into. A generated name that exists is skipped for another; no file is overwritten. |
| `--replay-rate N` | Lines a second of a replay, above zero. The default is 2000. |
| `--host ADDRESS` | Address to listen on. The default is `127.0.0.1`. |
| `--port N` | Port of the GUI server. The default is 8080. |

`--record` and `--record-dir` are two ways to write the same lines, so the
launcher refuses to take both. The exit status is 2 when the source cannot be
opened, with a message on standard error.

## The command path

On a board, the launcher sends `bus <i2c|spi>` and waits for its reply, then
`payload 1` and waits again (LP-2, LP-3). A command the panel issues is
queued and sent one at a time, each matched to its reply; a refusal and a
missing reply within two seconds become the line under the header, never an
exception. The two-second wait is a chosen value: the specification states
no duration for a bus to come up or for a command to be answered. `tare`,
`cal`, `calget` and `savedcd` wait for a `# ready` line first, because the
driver refuses them until the session is READY.

A command whose reply does not come within its wait is kept on a list of
suspects, oldest first, because the bench answers every command in order
and a late answer can only sit ahead of the reply to the command sent after
it. Only a line that can be a reply — one beginning `# ok`, `# err`,
`# bus`, `# payload` or `# run` — is tested against the suspects;
telemetry and the asynchronous lines leave the list as it is. A suspect
reply is dropped, the line under the header says which timed-out command
it may answer, and the command in flight keeps its turn for its own reply.
A line of another form means the oldest suspect's reply was lost; the line
is tested against the next suspect, and when none matches it serves the
command in flight. A command whose reply was a dropped one is not made a
suspect when its own wait then passes: its outcome is unknown and the line
under the header says so. That reading has a limit the order of replies
cannot resolve: a dropped line may have been the command's own reply
rather than the earlier suspect's late answer, and the controller reads
it as the suspect's answer, so if every reply was only slow, the marked
command's own late reply is applied to the command sent after it — two
consecutive slow replies bring that about. Command A times out, its late
reply is dropped as a suspect's and marks B, B times out as unknown, and
B's own late reply is then applied to the command C sent after it. Each
suspect leaves the list once its wait has passed by more than one further
wait, two waits past its own, because the command sent after a timeout
answers at least one wait later.

When the bus never answers, or a command cannot be written to the stream, the
Retry connect control, which is shown whenever the page has a board to command
and enabled only while the connection is refused, asks for the whole connect
sequence again and clears the suspects, and a late `# bus` answer resumes the
sequence on its own. The board is expected to hold every enabled sensor as
desired across a retry and re-enable it; that it does is UNCONFIRMED, the
specification stating the re-enabling only for a hub reset, so the panel keeps
its knowledge as the session's best account.

The bench reads commands while a `run` is printing, so a queued command goes
out as soon as no other command is in flight. While any sensor is enabled the
controller sends `run 1000` again after each `# done`. The one-second run
length bounds how long telemetry keeps flowing after the last sensor is
disabled, and how long the stream stays silent after a lost `# done` line,
the run length plus a two-second grace, before the controller sends another
run. The command-path line does not show the reply awaited to this routine
`run`; a `run` that is refused, gets no reply or ends without its done line
appears in the line's detail.

Every command line is validated before it is sent: ASCII, at most 64
characters, ending in one line feed (LP-1). An interval or a duration the
bench's parser would refuse, one above the unsigned 32-bit range, is refused
on the host and noted in the second status line.

A recording has no board to command. In a replay every command button is
disabled, drawn flat with a dashed outline, and its tooltip and the
command-path line say why.

## The panels

The page has a header, a strip under it and one view at a time. The strip holds
the view switcher and the lamps. Under the strip, on every view, sit the
command-path line with Retry and the note line, the silence alert and the
high-accuracy banner. The views are Live, Calibrate, Sensors, Health and, when
the launcher gave `--record-dir` or `--replay`, Session. The page opens on
Live, because the lamps carry the replay's progress and the recording state on
every view. Live holds the attitude panel, the calibration accuracy, the stream
and the motion plots; in a window narrower than 1024 px the attitude panel
takes the width, the calibration and stream panels share the next row, and
below 768 px every panel stacks. The layout uses NiceGUI's own elements with
Quasar and Tailwind classes and props, and CSS set from Python.

The look is shared by every family GUI (`pico_gui.theme`). The page is a dark
instrument panel: a near-black page, panels drawn as hairline boxes with a cyan
mark on two corners, phosphor-cyan live values, magenta for the guided
calibration, and four state colours: green for a good state, red for a fault,
blue for information and amber for a caution. A panel is named by a small,
spaced heading, set in capitals only when it is plain words, because capitals
would change a unit or a symbol. Each of the accelerometer, the gyroscope and
the magnetometer has one colour, the same on every view: the dot beside its
name, its plot and its calibration step. Explanations sit out of the reading
path, in an information icon's tooltip or in a collapsed section. The icons are
Material Icons, which NiceGUI serves from its own package, so the page loads no
asset from outside its own server.

The header names the instrument, BNO085, as its heading, with the source under
it. At its right end the link lamp reads the session state with an icon,
outlined in its state colour: grey for idle, green for connected and blue for
ended; a failure fills it red. Beside it, in smaller text, are a failure's
detail, the line count and any line dropped for being too long. The other lamps
sit at the right of the strip, each a word lit in a state colour: the stream
lamp is green while a sensor has a sample in the window on a connected session,
blue with samples in the window when the session is not connected, such as a
finished replay, unlit with none, and filled red while the silence alert shows;
the command lamp reads `commands` in green when the command path is live,
`connecting` in amber, `refused` filled red, and `no board` unlit in a replay;
the recording lamp, with a record directory, is red while a recording runs.
With a replay, the replay lamp shows the share of the recording read, as a thin
bar and a percentage, and `held` while the pass is held. The command-path line
under the strip shows the phase, the reply being waited for, the queue depth
and the last refusal, timeout or restart.

Under the command-path line a red alert banner reads "No sensor data for" a
number of seconds. It shows when the command path is live, this session has
enabled a sensor and the host has seen no new sensor line for longer than twice
the bench's one-second `run` renewal, 2 s, or twice the slowest report interval
commanded for an enabled sensor if that is longer. It counts from the last new
sensor line, or from the moment the first sensor was enabled or the path became
live. The replies of the bench do not reset it, and nor does a line that
exactly repeats a sensor's latest event time and sequence number. It states how
long the sensor data has been absent and asserts no cause. It clears at the
next sensor line, and a replay never shows it. The note line, at the right end
of the command-path line, gives the reason a control refused its input.

The Sensors view shows a table that lists each sensor that has reported, with
the state the session commanded, the commanded rate beside the delivered rate,
the sample count of the window and the latest accuracy as its LP-4 name. The G
line shows no accuracy, because its report carries a placeholder (1000-3625
§6.5.44.2). Below the table, the sensor select offers the thirteen sensors of
the LP-8 table with their maximum rates, naming the two rates the specification
marks unconfirmed; the interval input takes the report interval in microseconds
and Enable sends `cfg <id_hex> <us>`, Disable sends `off <id_hex>`. An interval
of zero is refused: a report interval of zero turns the sensor off (1000-3625
§5.4.1), which `cfg` would do while the bench keeps the sensor's desired entry,
so the panel disables with `off`. Before any sensor reports, the Sensors and
Health tables and the stream panel say so and what to do next: enable a sensor
in the Sensors view with a board, or wait for the recording in a replay. The
stream panel on Live lists each sensor with a sample in the window, with its
delivered rate to the nearest hertz, and the summary line at its foot counts
the replies and the lines not part of the protocol.

The attitude panel on Live shows a board turning in a three-dimensional view,
built from the same stream and sending no command of its own. The selector
picks one of the three rotation sources: the rotation vector (`05`), referenced
to magnetic north and gravity; the game rotation vector (`08`), referenced to
gravity alone and carrying no heading reference; or the gyro-integrated
rotation vector (`2A`), whose reference frame the specification leaves
UNCONFIRMED (LP-6). Selecting a source sends no command: the view takes that
source's latest sample at each page refresh, and a source that has printed
nothing leaves a note over the view: with a board, it names the sensor to
enable and offers the way to the Sensors view, or says the sensor is enabled
when this session enabled it; in a replay it says the recording has printed
none of that sensor so far. The reference of the selected source and the caveat
below sit in the information tooltip beside the selector. The view draws the
device frame of LP-6 — X to the right, Y along the face, Z out of the front
face — on the scene's own X, Y and Z. LP-6 does not confirm the direction of
the rotation the quaternion expresses or the axes of its reference frame, so
the board may show the inverse orientation. The drawn board is a schematic box,
long along X and short along Y; it stands for no particular breakout, so the
axis arrows, not the outline, are the reference.

Beside the board, the attitude panel shows yaw, pitch and roll as three large,
thin, cyan readouts with fixed-width digits, in degrees to two decimals, under
the name of the source they come from; each reads a dash while the source gives
no orientation. A hidden line holds the same reading as one sentence for a
screen reader. The convention sits in the information tooltip beside the
source's name: the angles are intrinsic Z-Y′-X″ angles: yaw about Z, then pitch
about the new Y, then roll about the newest X, with yaw and roll in (−180, 180]
and pitch in [−90, 90]. At either end of the pitch range, where the yaw and the
roll of one rotation are a single observable, roll reports zero and yaw takes
the whole of it. The game rotation vector's yaw has no heading reference.

The motion plots on Live show the calibrated accelerometer (`01`) in m/s², the
gyroscope (`02`) in rad/s and the magnetometer (`03`) in µT, each axis against
event time in seconds over the latest five seconds of that sensor's own clock
(LP-6). Only the sensor's `V` lines carry those values, so a recording made
with the payload off leaves them out, and a restart that steps the event clock
back starts a fresh window. The model keeps five seconds at the accelerometer's
LP-8 maximum of 500 Hz, the fastest plotted sensor; the retained samples cost
0.8 to 1.1 MiB per sensor that reports, by the width of its line, so about 11
MiB when thirteen sensors report `V` lines and at most about 15 MiB when all
thirteen report `G` lines. Each series is thinned to at most 300 points,
keeping the newest, and a chart redraws only when its sensor has a new sample,
at most 10 times a second. The three axes of a plot are its sensor's colour at
falling opacity for x, y and z, and beside the plot sit the sensor's latest x,
y and z values and a note giving the unit and the window. A sensor that has
printed no `V` line, either nothing or only `E` lines, shows no samples and its
identifier, and a line over the plot says what to do next: with a board, to
enable it in the Sensors view, or that it is enabled and no sample has arrived
when this session enabled it; in a replay, that the recording has printed no
sample of it so far. Only a backward step of the event time of 400 µs or more
starts a fresh window or counts as a fault; PR-3 allows smaller steps, which
stay inversions. An unflagged step of that size is a reconstruction fault under
PR-3: the health table's clock-faults column adds one, the window starts
afresh, and the count outlives the window. Each sensor counts the step at its
own next sample, unless the step is 10 ms or more: the page's clock then
follows it, and at the next refresh the window of every sensor that has not
reported since the step is cleared without counting, so only the sensors that
have reported since the step, before that refresh, count the fault. A step at
the first sample after a `# ready` or `# run` line is taken as a restart and
not counted; this flag is the GUI's rule, not PR-3's, so it hides a real
backward step that happens to fall there, and a recording that joins two passes
without one of those lines between them counts one fault per sensor at the
join. A replay Restart reads the recording into a new model, so its second pass
starts with empty figures. The board view, the readouts and the tables follow
the page refresh, at most 30 times a second; a table, the board's rotation and
every text are sent to the browser only when their content changed since the
last refresh.

The Health view shows the stream health table. For each sensor, over a rolling
two-second window of event time, it gives the delivered rate, the missing and
the repeated report counts, the timestamp inversions, the worst backward step,
the clock faults and the 99th-percentile jitter as a fraction of the nominal
interval. The rate comes from the event times the lines carry, so a burst of
lines in one USB chunk leaves it unchanged. The nominal interval is the
commanded one when this session sent `cfg` for that sensor, and otherwise the
median observed interval; the table's last column states which basis was used.
The G line's sequence is a placeholder, so it is left out of the gap counts,
and nothing is compared across a `# ready` or `# run` boundary, where the hub's
counters may have reset.

The Calibrate view opens with the guided calibration, described in the next
paragraph. Below it are the calibration procedure of 1000-3927 §3.2 as three
numbered columns, one per sensor, which stack in a window narrower than
1024 px, then a collapsed section that explains what the accuracy means, then
the routine switches with Calibrate and Read calibration state, the calibration
state, and the tare controls. Each column shows its sensor's current accuracy
(unreliable, low, medium or high, 1000-3927 §3.1.5) as a chip and as a meter of
four labelled segments, lit up to the current level in its colour, from red for
unreliable through orange and amber to green for high; a sensor that is not
reporting, or whose latest line is a G line, has a grey chip and an unlit
meter. The calibration panel on Live shows the same meters with the level's
name and a control that opens the Calibrate view. When every sensor whose
switch is on reports high accuracy, a green banner under the command-path line,
on every view, names them and says that the hub reports it. The gyroscope
switch starts off, so the line covers the accelerometer and the magnetometer
until the gyroscope is switched on; with no switch on there is no line. The
line goes when any of those sensors falls below high or stops reporting. A
sensor stops reporting when it has no sample in the Sensors table's window,
which ends at the newest event time of any sensor, so the page cannot tell from
the window when every sensor stops at once. Event times of different sensors
are not in order on the wire, so a sensor up to 10 ms ahead of that time is
skew and stays; a larger step back is read as a clock restart. The page does
not say that calibration is finished, because the accuracy is the hub's current
estimate and can fall again. The calibration state gives the last `# cal`
response decoded per LP-7, with the status and each routine's state, and the
last command response line as it was received. A `# ready` line clears the
decoded response, which then reads "no calibration response since the hub last
became ready", because the hub's calibration settings, the routines switched
on, do not persist across a reset (1000-3927 §3.1.1). Read calibration state
fills the response again. The gyroscope switch starts off: gyroscope
calibration needs the tremor of a hand and can cause drift without it (§3.1.3),
so a board on a bench should leave it off; this caution stands in amber under
the switches. The tare controls take the axes, 7 for X, Y and Z or 4 for Z
alone, and the basis, the rotation vector the tare is taken against: rotation,
game rotation, geomagnetic rotation, gyro-integrated rotation, ARVR-stabilised
rotation or ARVR-stabilised game rotation (1000-3625 §6.4.3.1). The tare
response is shown as received; the layout of its bytes is UNCONFIRMED (LP-7,
FW-2). Calibrate sends `cal <accel> <gyro> <mag>` from the three switches, of
which the gyroscope starts off, and also turns the planar-accelerometer and
on-table routines off (1000-3625 §6.4.6.1); Read calibration state sends
`calget` and the response is decoded like any `# cal` line.

The guided calibration leads through the procedure one sensor at a time. Start
needs a board; in a replay it is disabled with the reason in its tooltip, and
the panel shows no command. Start sends, one at a time and each only once the
controller has finished the one before, `cfg 01 10000`, `cfg 02 10000` and `cfg
03 10000`, which enable the accelerometer, the gyroscope and the magnetometer
reports at 100 Hz, the magnetometer's maximum rate in the LP-8 table, and then
`cal` with the routines switched on under Routines. A `cfg` counts as done when
the command path holds its sensor enabled at that interval, and `cal` when the
hub's calibration response reports status 0 and those routines on. A refusal, a
missing reply or a failed send stops the flow with the command path's reason,
in amber, and Start is offered again; with no routine switched on the flow
stops before sending anything. Then comes one step per routine switched on, in
the order of the procedure: accelerometer, gyroscope, magnetometer. The
gyroscope step is there only when its routine is on. While the flow runs, the
columns of the steps not taken are hidden and the others are numbered in turn.
The current step's column is outlined in magenta, and under its procedure a bar
and a line show how long the hub has reported high accuracy for that sensor.
The step passes once the hub has reported high continuously for 2 s, measured
on the event times of the sensor's own samples. A sample below high, an event
time that steps back, or a gap of more than 100 ms between two samples of the
sensor, ten report intervals at 10,000 µs and a value chosen here, not one the
specification gives, starts the hold again, as does the last sample the flow
saw leaving the retained history. Only samples that arrived while the step was
current count. When the page sees the sensor's stream silent, the Sensors
table's window empty or the stall warning showing, the step reads "the sensor
is not reporting" and the hold is zero; the page cannot tell a stream that
stopped on every sensor at once from the window, so it takes the stall warning
as well. Back returns to the previous step and starts its hold again, Skip
leaves a step unpassed, and Cancel ends the flow; a command already sent
stays with the command path, and the three 100 Hz report intervals Start set
stay in place, because Cancel restores nothing. The steps are fixed when Start is pressed, so a
switch moved later changes neither the steps nor the routines. After the last
step a summary lists each step's result, reached high and held or skipped,
beside the level the hub reports now, which can have fallen since. The summary
offers Save to flash, which asks for a confirmation stating that the hub saves
the dynamic calibration data it holds now to its flash record system (Save DCD,
1000-3625 §6.4.5), and sends `savedcd` only once confirmed. Beside it the panel
says that `savedcd` was sent, and shows a refusal with the command path's
reason, which carries the bench's `# err` reply. It claims no acceptance until
the hub's Save DCD response arrives, because LP-7 prints that `# dcd` line only
for an accepted command; the line shows its status, 0 for success. The model
keeps one response line, so a second `# dcd` line identical to the last
response line before the save, or a `# cal` or `# resp` line that replaces it
before the page reads it, is not seen as a response. A refusal that is new
since the send reads as a failed save, as for every other command. The command
path writes no detail on success and keeps the last one, so after a refusal a
retry that leaves the detail unchanged is either accepted or refused again in
the same words, and the page cannot tell which: the save stays sent, its text
quotes the earlier refusal, says the two cannot be told apart and that the
Save DCD response has not arrived, and Save stays offered. Only the `# dcd`
line or a new detail settles it. After a save is sent, a Tare or a Read
calibration state can replace the bench's single wait for a response (LP-7),
and the `# dcd` line then never prints, so the page keeps saying that the
response has not arrived; neither is locked. Saving is optional:
the summary quotes 1000-3927 §3.4, by which the hub stores updated calibration
data in RAM every 5 seconds and, at a reset other than power-up, keeps the last
stored data in flash. Close ends the flow from the summary.

While the flow runs, which is while it prepares the hub, during a step and
while the save is being sent, Calibrate and the Sensors view's Enable and
Disable are disabled in the dashed inactive style, with a tooltip that names
the guided calibration; Tare is disabled while the flow prepares the hub, because an
accepted command replaces the bench's single wait for a response (LP-7) and a
`tare` would end the wait for the `cal` response. Read calibration state stays
on, also while a save waits for its response: its response is of the same kind
as `cal`'s, and one that matches the routines chosen ends the flow's wait. The flow waits for the hub's calibration
response with no time limit, because the response can be lost silently (LP-7)
and no time for it is documented; its status line names Cancel and Read
calibration state as the ways out. While `cal` waits for the hub's `# ready`
the status line says so. During a step the flow stops with its reason when the
step's sensor leaves the enabled set, when the command path is no longer live,
and when the hub's calibration response is gone, which a `# ready` line
causes, or names other routines than the ones chosen. For a gone response the
reason says that the bench printed `# ready` and that the calibration settings
do not persist across a hub reset (1000-3927 §3.1.1), so the routines are
unconfirmed; the settings do not
persist across a reset (1000-3927 §3.1.1) and the flow does not send `cal`
again. A Disable, a reset or a manual `cal` from a terminal that changes the
routines is handled this way, while one that leaves them as chosen is not a
fault; a tare is not a fault during a step, because it leaves the calibration
alone.

Commands the panels do not offer: `info`, which prints the constants the bench
harness needs and has no use in a panel, `stat` and `heap`, read-only reports a
terminal session serves as well, `flush`, which asks a batching sensor to
deliver at once, and `tarepersist`, `pdcd`, `cleardcd`, `reset`, `boot` and
`trace`, which write the hub's flash or disrupt the session. The panels leave
all of them to a terminal on the bench. `savedcd` also writes the hub's flash;
the page offers it only in the guided flow's summary, behind a confirmation.

The Session view holds the recording panel when the launcher was given
`--record-dir`. Start opens a file whose name is generated from the time, so no
name is typed into the browser, and shows the file being written beside a red
recording chip, which is grey while idle; while a recording runs, Start is
disabled and a direct call to it refuses with the panel's message. Stop closes
it and waits for a write in progress, so a stalled disk delays it. The panel
then names the file written and the number of lines it holds, until the next
recording starts. A recording that cannot be written, for instance on a full
disk, is noted in the panel and the session keeps reading.

The Session view holds the replay panel for `--replay`. It shows the fraction
of the recording the pass has read, as a percentage and as a bar. Hold pauses
the pass where it stands, Resume continues it, and Restart stops the pass and
reads the recording again into a fresh model; until new samples arrive the
charts and the board keep their last drawing, although each note reads that
there are no samples. A recording runs across passes: a pass that ends leaves
the recording attached, so Restart keeps writing the same file.

## Record and replay

`--record` writes the lines the session received, one per line, with no
timestamps, and flushes each line. The lines are as the framer returns them: an
empty line is absent, an overlong line is absent, a CR LF pair is one line feed
and a byte outside ASCII is written as `?`. A recording needs no conversion to
serve as a replay or a test fixture. `tests/data/README.md` records where each
file in `tests/data` came from.

A recording that cannot be written, for instance on a full disk, ends the
session with the reason shown in the status. A recording started from the
record button does not end the session; it stops and the panel says why.

## Port forwarding

VS Code does not forward the port by itself. Once the server has bound its
port, the launcher prints these steps. To open the GUI on the host:

1. Run **Forward a Port** from the Command Palette (F1) and enter the port
   the launcher names. A notification will tell you the localhost port you
   should use.
2. Open the localhost port the notification names in the browser, for
   example `http://localhost:4123`.

A temporary forward lasts for the duration of the VS Code session. VS Code's
documentation does not describe stopping a forward before the session ends.

The steps follow the Dev Containers documentation
([forwarding or publishing a port](https://code.visualstudio.com/docs/devcontainers/containers#_forwarding-or-publishing-a-port)).

Press Ctrl+C in the terminal to stop the server. When the port cannot be
bound, the launcher prints no steps, says so on standard error and exits with a
non-zero status. Use `--port` to choose another port when 8080 is taken.

## Checks

Run from this directory.

```sh
uv lock --check
ruff check --config ruff.toml .
ruff format --check .
uv run --locked mypy
uv run --locked --python 3.14 pytest -q -W error
uv run --locked --python 3.11 pytest -q -W error
```

`ruff` must be the version that the House configuration pins. mypy runs in
strict mode over `src` and `tests`, with the `pico_tooling` interface declared
in `stubs`.

`tests/test_transfer_rules.py` enforces four rules that keep this directory
movable to a repository of its own:

1. `pico_gui` imports nothing from any `pico_gui_<device>` package.
2. No file here refers to a path outside this directory. The one exception is
   the `extend` line of `ruff.toml`, which names the House configuration.
3. This directory depends on no firmware build or C++ build tool. It uses
   the device protocol through the specification's requirement IDs.
4. Device access goes only through the `pico_gui` transport adapter over
   `pico_tooling.device_proxy`.

The user-interface tests run the page in NiceGUI's headless user simulation,
which drives the page builders the same version of the framework serves in a
browser. `tests/bno085/test_parity.py` feeds the recordings of
`tests/data` through the model and checks the figures against the bench
harness's own functions on the same lines; the expected figures are committed
with the test.

## Dependencies

The runtime dependencies are NiceGUI, pinned exactly, and pico-tooling, a git
dependency on its `v0.2.3` tag. pytest, mypy and pytest-asyncio are
development dependencies. `uv.lock` records each registry package with its
hash and the git dependency by the commit its tag names, including
transitive packages.

pico-tooling ships no `py.typed`, so strict mypy treats the installed package
as untyped. `stubs/pico_tooling` declares the part of its interface that
`pico_gui` uses, so mypy checks the adapter against a typed interface; the
stubs go when the package ships a `py.typed`.

Setting `PYTHONWARNDEFAULTENCODING=1` for the test run, which PY-02.5 uses to
find text I/O without an encoding, fails at import: NiceGUI opens a file
without naming its encoding. Review checks this package's text I/O instead.
