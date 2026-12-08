"""Reading the 64-square occupancy grid, and filtering the noise out of it.

Three separate jobs live here, and keeping them separate is the point:

    occupancy_from_board()   what the board SHOULD look like, from a chess
                             position. Pure arithmetic, no hardware.
    OccupancySensor          what the board actually looks like, from the
                             sensor grid. Real and fake versions.
    Debouncer                deciding when a reading is trustworthy enough to
                             act on.

The occupancy mask is a plain 64-bit int. Bit i is set when square i holds a
piece, where i is python-chess's numbering: a1 == 0, h8 == 63. Everything in
the sensing stack speaks this one format -- sensing/inference.py compares a
sensor reading against occupancy_from_board() of a candidate position, so if
the two ever disagreed about bit order nothing would work at all.

Physical rule 3 lives just outside this file: the sensor grid is IGNORED while
the gantry is moving, because our own carriage magnet passing underneath reads
as a piece. Nothing here can detect that on its own, so the caller (the state
machine) is responsible for only polling once the carriage has parked, and for
calling Debouncer.reset() after motion so readings taken mid-move cannot be
mistaken for a settled board.
"""

import time

import chess

import config


NUM_SQUARES = config.BOARD_FILES * config.BOARD_RANKS

# Every square occupied. Handy for range-checking a mask that came off the wire.
FULL_BOARD_MASK = (1 << NUM_SQUARES) - 1


# --- Wiring constants -------------------------------------------------------
#
# THESE SHOULD MOVE TO config.py once the sensor board is wired. The pin numbers
# are PROVISIONAL: pick the real ones when the board is built and change them
# here.

# Four CD74HC4067 16-channel multiplexers (the materials list), 4 * 16 = 64
# squares. All four share the same four select lines S0..S3, and each one's SIG
# pin goes to its own Pi input. The Pi reads them, not the Arduino Nano, because
# GRBL uses up the Nano's pins for the motors, limit switches and magnet.
#
# BCM GPIO numbers on the Pi header.
MUX_SELECT_PINS = (5, 6, 13, 19)    # S0, S1, S2, S3 (S0 is the lowest bit)
MUX_SIGNAL_PINS = (17, 27, 22, 23)  # SIG of mux 0, 1, 2, 3
MUX_CHANNELS = 16

# How long to wait after changing the select lines before reading. The chip
# switches in well under a microsecond, so this is generous; a whole scan is
# still 16 waits, a few milliseconds at most in Python.
MUX_SETTLE_S = 10e-6

# Reed switches wired between each mux channel and ground, with the Pi's
# internal pull-up on the SIG pin. An OPEN switch (no magnet) reads HIGH and a
# CLOSED switch (piece present) reads LOW. Wiring it this way needs no
# external resistors.
SENSOR_ACTIVE_LOW = True


def occupancy_from_board(board):
    """Return the 64-bit occupancy mask for a python-chess Board.

    Bit i is set when square i holds a piece of either colour. This is the most
    reused function in the sensing stack: move inference works by playing a
    candidate move, calling this, and comparing the result with what the sensors
    read.
    """
    mask = 0
    # python-chess already keeps a mask like this in board.occupied, but we
    # build it from piece_at() so that the bit order is defined here, in the
    # open, rather than inherited from a library detail.
    for square in chess.SQUARES:
        if board.piece_at(square) is not None:
            mask |= 1 << square
    return mask


def mask_from_squares(squares):
    """Return the mask with exactly these square indices set. Mostly for tests."""
    mask = 0
    for square in squares:
        mask |= 1 << square
    return mask


def squares_in_mask(mask):
    """Return a sorted list of the square indices set in a mask."""
    return [square for square in chess.SQUARES if mask & (1 << square)]


def is_occupied(mask, square):
    """True when the mask says this square holds a piece."""
    return bool(mask & (1 << square))


def format_mask(mask):
    """Return the mask as eight lines of ASCII, rank 8 at the top.

    '#' is an occupied square, '.' is empty. This is for the screen and for test
    failure messages -- staring at a 64-bit hex number to find which square is
    wrong is miserable.
    """
    lines = []
    for rank in range(config.BOARD_RANKS - 1, -1, -1):
        row = []
        for file_index in range(config.BOARD_FILES):
            square = chess.square(file_index, rank)
            row.append("#" if is_occupied(mask, square) else ".")
        lines.append(" ".join(row))
    return "\n".join(lines)


def _check_mask(mask):
    """Raise unless mask is a plain 64-bit non-negative int.

    Catching a bad shift here turns a silent wrong-square bug into an immediate,
    obvious failure.
    """
    if not isinstance(mask, int) or isinstance(mask, bool):
        raise TypeError("occupancy mask must be an int, got %r" % (mask,))
    if mask < 0 or mask > FULL_BOARD_MASK:
        raise ValueError(
            "occupancy mask must fit in %d bits, got %r" % (NUM_SQUARES, mask)
        )
    return mask


class OccupancySensor(object):
    """Abstract base for anything that can report which squares are occupied.

    Subclasses implement read_raw(). "Raw" means exactly that: one instantaneous
    look at the grid, with no filtering. Feed it to a Debouncer before believing
    it.
    """

    def read_raw(self):
        raise NotImplementedError("subclasses must implement read_raw()")

    def close(self):
        """Release any hardware. The fake does not need it; the real one does."""
        pass


class FakeOccupancySensor(OccupancySensor):
    """A sensor grid made of a single variable.

    Used by every test and by the simulator: set the mask by hand, or from a
    python-chess Board, and read_raw() hands it straight back. No hardware, no
    timing, no noise unless a test adds some by calling set_mask() repeatedly.
    """

    def __init__(self, mask=0):
        self._mask = _check_mask(mask)
        self.read_count = 0     # lets a test prove polling actually happened

    def set_mask(self, mask):
        self._mask = _check_mask(mask)

    def set_from_board(self, board):
        self._mask = occupancy_from_board(board)

    def read_raw(self):
        self.read_count += 1
        return self._mask


class MuxOccupancySensor(OccupancySensor):
    """The real grid: 64 reed switches on four CD74HC4067 multiplexers.

    Square numbering assumed by the wiring: mux m, channel c is square
    m * 16 + c, so mux 0 carries a1..h2 and mux 3 carries a7..h8. When the board
    is wired, either wire it to match or change the arithmetic in read_raw().

    select_pins and signal_pins are passed in by the tests. On the Pi, leave
    them out and the class opens the real pins itself. Each select pin needs a
    settable .value (0 or 1); each signal pin's .value must be 1 when the
    selected square holds a piece. gpiozero does that flip for us: with
    pull_up=True it reports a LOW pin (switch closed) as 1.
    """

    def __init__(self, select_pins=None, signal_pins=None,
                 active_low=SENSOR_ACTIVE_LOW, sleep=time.sleep):
        self._owns_pins = select_pins is None and signal_pins is None
        if self._owns_pins:
            # gpiozero is imported HERE and not at the top of the file. It only
            # works on a Pi, and this module has to import on a Windows laptop
            # with nothing plugged in, or no test in the project could run.
            # (gpiozero comes with Raspberry Pi OS and works on the Pi 5, where
            # the older RPi.GPIO library does not.)
            from gpiozero import DigitalInputDevice, DigitalOutputDevice
            select_pins = [DigitalOutputDevice(pin) for pin in MUX_SELECT_PINS]
            signal_pins = [DigitalInputDevice(pin, pull_up=active_low)
                           for pin in MUX_SIGNAL_PINS]
        elif select_pins is None or signal_pins is None:
            raise ValueError("pass both select_pins and signal_pins, or neither")

        self._select = list(select_pins)
        self._signal = list(signal_pins)
        self._sleep = sleep
        if (1 << len(self._select)) != MUX_CHANNELS:
            raise ValueError("a CD74HC4067 needs 4 select pins, got %d" % len(self._select))
        if len(self._signal) * MUX_CHANNELS != NUM_SQUARES:
            raise ValueError(
                "%d muxes * %d channels does not cover %d squares"
                % (len(self._signal), MUX_CHANNELS, NUM_SQUARES)
            )

    def read_raw(self):
        mask = 0
        for channel in range(MUX_CHANNELS):
            # Put the channel number on S0..S3, S0 being the lowest bit. All
            # four muxes switch together, so one channel covers 4 squares.
            for bit, pin in enumerate(self._select):
                pin.value = (channel >> bit) & 1
            self._sleep(MUX_SETTLE_S)
            for mux, pin in enumerate(self._signal):
                if pin.value:
                    mask |= 1 << (mux * MUX_CHANNELS + channel)
        return mask

    def close(self):
        """Release the pins, but only if this object is the one that opened them."""
        if self._owns_pins:
            for pin in self._select + self._signal:
                pin.close()


class Debouncer(object):
    """Holds a sensor reading at arm's length until the whole board sits still.

    Why WHOLE-BOARD and not per-square: a per-square debounce lets each square
    settle on its own schedule, so the mask you finally hand to move inference
    is stitched together from different instants -- square e2 as it was 300 ms
    ago, square e4 as it is now. A half-finished move can look exactly like a
    completed different move that way. Whole-board means one timer for all 64
    bits: any square changing restarts it, so a mask that comes out of here is
    one snapshot of a board that was completely motionless. It also matches how
    a turn actually ends -- the player moves, lifts their hand away, and
    everything stops at once.

    The cost is real and intended: a hand resting over one square forever means
    no report ever comes, and the screen keeps saying "waiting for the board to
    settle". That is the correct behaviour.

    Why time_fn and now: the clock is injected instead of called directly, so a
    test can hand in a function that returns whatever number it likes and step
    it forward by hand. That turns "wait 100 ms and see" into instant
    arithmetic, and the tests never sleep.

    Why time.monotonic and never time.time: a Raspberry Pi has no
    battery-backed real-time clock. Its wall clock is wrong at boot and then
    JUMPS, possibly by years, the moment NTP syncs after the network comes up.
    A debounce built on wall-clock time would fire instantly or never fire at
    all the moment that happens. monotonic only ever counts forward from an
    arbitrary zero, which is all a stopwatch needs.
    """

    def __init__(self, hold_s=None, time_fn=None):
        self.hold_s = config.SENSOR_DEBOUNCE_S if hold_s is None else hold_s
        self.time_fn = time.monotonic if time_fn is None else time_fn
        self._candidate = None          # the mask currently being timed
        self._deadline = None           # the time it becomes believable
        self._last_reported = None      # so a settled board is reported once

    def update(self, raw_mask, now=None):
        """Feed one raw reading in. Return the stable mask, or None.

        A mask is returned exactly once, on the poll where it has held steady
        for hold_s and it differs from whatever was reported last. Every other
        call returns None, so the caller can poll at SENSOR_POLL_HZ forever and
        only hear about real changes.
        """
        if now is None:
            now = self.time_fn()

        if raw_mask != self._candidate:
            self._candidate = raw_mask
            # Store the deadline rather than the start time and subtract later.
            # Both are one line, but "now - started < hold_s" loses the exact
            # boundary to floating-point rounding: a clock that reached exactly
            # started + hold_s can subtract back to a hair under hold_s and the
            # sample gets rejected. Comparing against a deadline computed once
            # has no such gap.
            self._deadline = now + self.hold_s

        # A reading that has held for exactly the hold time has met the
        # requirement, so this is "still early", not "not yet finished".
        if now < self._deadline:
            return None

        if raw_mask == self._last_reported:
            return None

        self._last_reported = raw_mask
        return raw_mask

    def reset(self):
        """Forget everything seen so far.

        Call this after the gantry has moved and parked. Readings taken while
        the carriage was under the board are worthless -- our own magnet reads
        as a piece -- and this makes sure none of them can count toward the next
        settled reading, and that the board gets re-reported even if the mask
        happens to match the last one.
        """
        self._candidate = None
        self._deadline = None
        self._last_reported = None

    def settling(self):
        """True when a reading is being timed but has not been reported yet."""
        return self._candidate is not None and self._candidate != self._last_reported


def make_occupancy_sensor(**kwargs):
    """Return the fake or the real sensor, per config.USE_FAKE_HARDWARE."""
    if config.USE_FAKE_HARDWARE:
        return FakeOccupancySensor(**kwargs)
    return MuxOccupancySensor(**kwargs)
