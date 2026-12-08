"""Bench test for the reed switch grid. Run it on the Pi, from the repo folder.

    python -m tools.scan_test live           print the board every time it changes
    python -m tools.scan_test walk           one square at a time: finds dead,
                                             stuck and swapped wires
    python -m tools.scan_test reliability    requirement 4: 200 reads of a known
                                             setup, at least 99% exactly right

Add --mockup for the 4 x 4 mock-up. It uses multiplexer 0 only, and channel c
is mock-up square c: C0-C3 are a1-d1, C4-C7 are a2-d2, and so on.

Park the carriage off the squares first. Its magnet reads as a piece.
"""

import argparse
import datetime
import os
import sys
import time

import config
from sensing import occupancy


FILES = "abcdefgh"
POLL_S = 1.0 / config.SENSOR_POLL_HZ
RESULTS_DIR = "test-results"

# A hand putting a piece down brushes past the neighbours, so a walk step waits
# for a longer quiet spell than the game's debounce before it judges a square.
WALK_HOLD_S = 0.3

REQUIRED_PERCENT = 99.0


# ---------------------------------------------------------------------------
# Square names and masks (pure, tested in tests/test_tools.py)
# ---------------------------------------------------------------------------

def board_size(mockup):
    return 4 if mockup else config.BOARD_FILES


def square_bit(file_index, rank_index, size):
    """Bit in the raw mask for this square.

    On the full board this is python-chess numbering (a1 = 0, h8 = 63), which
    is what sensing/occupancy.py reads. On the mock-up it is the mux channel.
    """
    return rank_index * size + file_index


def square_name(bit, size):
    return FILES[bit % size] + str(bit // size + 1)


def bit_for_name(name, size):
    name = name.strip().lower()
    file_index = FILES.find(name[:1])
    try:
        rank_index = int(name[1:]) - 1
    except ValueError:
        rank_index = -1
    if not (0 <= file_index < size and 0 <= rank_index < size):
        raise ValueError("%r is not a square on a %d x %d board" % (name, size, size))
    return square_bit(file_index, rank_index, size)


def names_in(mask, size):
    return [square_name(bit, size) for bit in range(size * size) if mask >> bit & 1]


def render(mask, size):
    """The board as text, rank 1 at the bottom. '#' = piece, '.' = empty."""
    lines = ["   " + " ".join(FILES[:size])]
    for rank in range(size - 1, -1, -1):
        row = ["#" if mask >> square_bit(f, rank, size) & 1 else "."
               for f in range(size)]
        lines.append("%d  %s" % (rank + 1, " ".join(row)))
    return "\n".join(lines)


def expected_mask(setup, size):
    """The mask a known setup should read as.

    "start" is the starting position: ranks 1, 2, 7 and 8. The mock-up has no
    room for two armies, so there it is ranks 1 and 2.
    "full" and "empty" are what they say. Anything else is a list of squares,
    like "a1,c3,d4".
    """
    if setup in ("start", "full", "empty"):
        if setup == "start":
            ranks = (0, 1) if size == 4 else (0, 1, size - 2, size - 1)
        elif setup == "full":
            ranks = range(size)
        else:
            ranks = ()
        return sum(1 << square_bit(f, r, size) for r in ranks for f in range(size))
    return sum(1 << bit_for_name(name, size) for name in setup.split(",") if name.strip())


def judge_square(expected_bit, mask, size):
    """What one walk step saw: (verdict, other squares that lit up).

    ok       only the square we asked for
    extra    that square and others too
    swapped  other squares, but not that one
    dead     nothing at all
    """
    others = names_in(mask & ~(1 << expected_bit), size)
    hit = bool(mask >> expected_bit & 1)
    if hit:
        return ("extra", others) if others else ("ok", [])
    return ("swapped", others) if others else ("dead", [])


def describe(name, verdict, others):
    if verdict == "ok":
        return "%s: OK" % name
    if verdict == "dead":
        return ("%s: nothing lit up (dead switch, broken wire, or the switch "
                "sits too far from the piece magnet)" % name)
    if verdict == "swapped":
        return ("%s: lit up as %s instead (the wires for these squares are "
                "probably swapped)" % (name, " ".join(others)))
    return ("%s: lit up, but so did %s (wires touching, or a switch close "
            "enough to feel the next square's piece)" % (name, " ".join(others)))


def walk_summary(stuck, results, size):
    """results is a list of (name, verdict, others) in walk order."""
    good = sum(1 for _name, verdict, _others in results if verdict == "ok")
    lines = ["Walk test, %d x %d board: %d of %d squares OK"
             % (size, size, good, len(results))]
    if stuck:
        lines.append("Read a piece on an EMPTY board: %s (switch stuck shut, "
                     "wire shorted to ground, or the carriage parked under it)"
                     % " ".join(names_in(stuck, size)))
    lines += [describe(name, verdict, others)
              for name, verdict, others in results if verdict != "ok"]
    return "\n".join(lines)


def score_reads(reads, expected):
    """Requirement 4. Returns (whole-board reads exactly right, {bit: misses})."""
    exact = 0
    misses = {}
    for mask in reads:
        diff = mask ^ expected
        if not diff:
            exact += 1
        bit = 0
        while diff:
            if diff & 1:
                misses[bit] = misses.get(bit, 0) + 1
            diff >>= 1
            bit += 1
    return exact, misses


def reliability_summary(exact, total, misses, size):
    percent = 100.0 * exact / total if total else 0.0
    verdict = "PASS" if percent >= REQUIRED_PERCENT else "FAIL"
    lines = ["Requirement 4: %d of %d reads exactly right (%.1f%%), needs %.0f%%: %s"
             % (exact, total, percent, REQUIRED_PERCENT, verdict)]
    for bit, count in sorted(misses.items(), key=lambda item: -item[1]):
        lines.append("  %s wrong in %d reads" % (square_name(bit, size), count))
    return "\n".join(lines)


# ---------------------------------------------------------------------------
# Talking to the board
# ---------------------------------------------------------------------------

def open_reader(size):
    """Return (sensor, read) where read() gives the mask for this board size.

    Multiplexers 1-3 can be left unwired for the mock-up: with the pull-up on,
    an unwired SIG pin reads as an empty square.
    """
    try:
        sensor = occupancy.MuxOccupancySensor()
    except ImportError:
        sys.exit("Run this on the Pi: it needs gpiozero, which comes with "
                 "Raspberry Pi OS.")
    board_bits = (1 << size * size) - 1
    return sensor, lambda: sensor.read_raw() & board_bits


def wait_for(read, done, timeout_s, hold_s=WALK_HOLD_S):
    """Poll until a settled reading makes done(mask) true. None on timeout."""
    debouncer = occupancy.Debouncer(hold_s=hold_s)
    deadline = time.monotonic() + timeout_s
    while time.monotonic() < deadline:
        mask = debouncer.update(read())
        if mask is not None and done(mask):
            return mask
        time.sleep(POLL_S)
    return None


def save(kind, text):
    os.makedirs(RESULTS_DIR, exist_ok=True)
    stamp = datetime.datetime.now().strftime("%Y-%m-%d-%H%M")
    path = os.path.join(RESULTS_DIR, "%s-%s.txt" % (kind, stamp))
    with open(path, "w") as handle:
        handle.write(text + "\n")
    print("Saved to %s" % path)


# ---------------------------------------------------------------------------
# The three tests
# ---------------------------------------------------------------------------

def run_live(read, size):
    print("Watching the board. Ctrl+C to stop.\n")
    debouncer = occupancy.Debouncer()
    flips = {}
    raw_last = read()
    shown = None
    try:
        while True:
            raw = read()
            for name in names_in(raw ^ raw_last, size):
                flips[name] = flips.get(name, 0) + 1
            raw_last = raw
            mask = debouncer.update(raw)
            if mask is not None:
                if shown is not None:
                    on = names_in(mask & ~shown, size)
                    off = names_in(shown & ~mask, size)
                    print("%s  on: %s   off: %s" % (time.strftime("%H:%M:%S"),
                                                   " ".join(on) or "-",
                                                   " ".join(off) or "-"))
                print(render(mask, size) + "\n")
                shown = mask
            time.sleep(POLL_S)
    except KeyboardInterrupt:
        pass
    print("\nRaw changes per square while watching (a square nobody touched "
          "should be 0; a placed-then-lifted piece is 2):")
    for name, count in sorted(flips.items(), key=lambda item: -item[1])[:12]:
        print("  %s  %d" % (name, count))


def run_walk(read, size, timeout_s):
    input("Clear every piece off the board and park the carriage, then press Enter.")
    stuck = wait_for(read, lambda _mask: True, timeout_s=5.0) or 0
    if stuck:
        print("Already reading a piece on: %s. Carrying on without them."
              % " ".join(names_in(stuck, size)))

    results = []
    for bit in range(size * size):
        name = square_name(bit, size)
        print("Put a piece on %s ..." % name)
        mask = wait_for(read, lambda m: m & ~stuck, timeout_s)
        verdict, others = ("dead", []) if mask is None else judge_square(bit, mask & ~stuck, size)
        print("  " + describe(name, verdict, others))
        results.append((name, verdict, others))
        if mask is not None:
            print("  Lift it off.")
            wait_for(read, lambda m: not (m & ~stuck), timeout_s)

    text = walk_summary(stuck, results, size)
    print("\n" + text)
    save("walk", text)


def run_reliability(read, size, setup, count):
    expected = expected_mask(setup, size)
    print("Set up exactly this, park the carriage, then press Enter:\n")
    print(render(expected, size))
    input()
    reads = []
    for _ in range(count):
        reads.append(read())
        time.sleep(POLL_S)
    exact, misses = score_reads(reads, expected)
    text = reliability_summary(exact, len(reads), misses, size)
    print(text)
    save("reliability", text)


def main(argv=None):
    parser = argparse.ArgumentParser(description=__doc__.split("\n")[0])
    parser.add_argument("test", choices=("live", "walk", "reliability"))
    parser.add_argument("--mockup", action="store_true",
                        help="the 4 x 4 mock-up on multiplexer 0")
    parser.add_argument("--timeout", type=float, default=20.0,
                        help="walk: seconds to wait on each square (default 20)")
    parser.add_argument("--setup", default="start",
                        help="reliability: start, full, empty, or squares like a1,c3")
    parser.add_argument("--reads", type=int, default=200,
                        help="reliability: how many reads (default 200)")
    args = parser.parse_args(argv)

    size = board_size(args.mockup)
    sensor, read = open_reader(size)
    try:
        if args.test == "live":
            run_live(read, size)
        elif args.test == "walk":
            run_walk(read, size, args.timeout)
        else:
            run_reliability(read, size, args.setup, args.reads)
    finally:
        sensor.close()


if __name__ == "__main__":
    main()
