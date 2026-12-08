"""Bench tool for the gantry: set up GRBL, calibrate it, and drive real moves.
Run it on the Pi from the repo folder, with the Nano plugged in by USB.

    python -m tools.gantry settings      send hardware/grbl-settings.txt to GRBL
    python -m tools.gantry status        state, position, and which switches GRBL
                                         sees pressed (--watch to keep checking)
    python -m tools.gantry jog           drive the carriage from the keyboard
    python -m tools.gantry steps x       steps/mm calibration (open question 6)
    python -m tools.gantry offset        measure the homing offset (open question 7)
    python -m tools.gantry repeat        requirement 5: homing repeatable within 1 mm
    python -m tools.gantry move g1f3 f3g1 --repeat 10
                                         drag pieces with the real planner
                                         (requirements 1, 2 and 3)
    python -m tools.gantry magnet 10     magnet on for 10 minutes: the heat test

Opening the serial port resets the Nano, so every command that moves starts by
homing or unlocking. Ctrl+C at any point turns the magnet off before exiting.
"""

import argparse
import datetime
import os
import sys
import time

import chess

import config
from motion import planner
from motion.driver import ControllerError, MotionError, parse_status


SETTINGS_FILE = os.path.join("hardware", "grbl-settings.txt")
RESULTS_DIR = "test-results"
REPEAT_LIMIT_MM = 1.0           # requirement 5
MOVE_LIMIT_S = 7.0              # requirement 1

# Letters GRBL 1.1 puts in the Pn: field of a status report, for each input pin
# it currently sees as active.
PIN_NAMES = {
    "X": "X limit switch", "Y": "Y limit switch", "Z": "Z limit switch",
    "P": "probe", "D": "door", "H": "feed hold button", "R": "reset button",
    "S": "cycle start button",
}


# ---------------------------------------------------------------------------
# Pure helpers (tested in tests/test_tools.py)
# ---------------------------------------------------------------------------

def read_settings(path):
    """The $ lines of a GRBL settings file, comments after ';' removed."""
    lines = []
    with open(path) as handle:
        for raw in handle:
            line = raw.split(";")[0].strip()
            if line:
                lines.append(line)
    return lines


def pressed_pins(status_line):
    """Letters from the Pn: field, e.g. ['X', 'Y']. Empty when nothing is pressed."""
    for field in (status_line or "").strip().strip("<>").split("|"):
        if field.startswith("Pn:"):
            return list(field[3:])
    return []


def new_steps_per_mm(current, commanded_mm, measured_mm):
    """Told to go commanded_mm, really went measured_mm: scale steps/mm to match."""
    if measured_mm <= 0:
        raise ValueError("measured distance must be positive")
    return current * commanded_mm / measured_mm


def new_homing_offset(old_offset, a1_reads_as):
    """Where the switches really are, in board millimetres.

    After homing, the carriage was told it stands at old_offset. The true centre
    of a1 then read as a1_reads_as, when it should read (0, 0). Shift the offset
    by the same amount and a1 lands on zero.
    """
    return (old_offset[0] - a1_reads_as[0], old_offset[1] - a1_reads_as[1])


def repeat_summary(readings):
    """readings: one tuple of numbers per trial (one or two axes)."""
    if not readings:
        return "Requirement 5: no readings taken"
    lines = []
    passed = True
    for axis in range(len(readings[0])):
        values = [reading[axis] for reading in readings]
        spread = max(values) - min(values)
        passed = passed and spread <= REPEAT_LIMIT_MM
        lines.append("  axis %d: spread %.2f mm over %d trials (min %.2f, max %.2f)"
                     % (axis + 1, spread, len(values), min(values), max(values)))
    head = ("Requirement 5: homing repeatable within %.1f mm: %s"
            % (REPEAT_LIMIT_MM, "PASS" if passed else "FAIL"))
    return "\n".join([head] + lines)


# ---------------------------------------------------------------------------
# Talking to GRBL
# ---------------------------------------------------------------------------
# These reach into the driver's serial helpers on purpose: the bench tool and
# the game then talk to GRBL with exactly the same code.

def connect(port):
    from motion.driver import GrblMotionDriver
    try:
        return GrblMotionDriver(port=port)
    except ImportError:
        sys.exit("pyserial is missing. On the Pi: pip install pyserial")


def send(driver, line):
    driver._send_line(line)


def raw_status(driver):
    driver._send_realtime("?")
    deadline = time.monotonic() + 2.0
    while time.monotonic() < deadline:
        line = driver._read_line()
        if line.startswith("<"):
            return line
    return None


def unlock(driver):
    """Clear the power-up alarm without homing, for tests that don't need it."""
    send(driver, "$X")
    for line in ("G21", "G90", "G94"):
        send(driver, line)


def home(driver):
    print("Homing...")
    try:
        driver.home()
    except ControllerError as error:
        sys.exit("Homing failed: %s\nCheck the limit switches with "
                 "`python -m tools.gantry status --watch`." % error)


def move_to(driver, x_mm, y_mm, drag=False):
    driver.run_segment({
        "kind": "drag" if drag else "travel",
        "points": [driver.position(), (x_mm, y_mm)],
        "why": "bench move",
    })
    driver.wait_until_idle()


def run_plan(driver, segments):
    for segment in segments:
        print("  " + segment["why"])
        driver.run_segment(segment)
    driver.wait_until_idle()


def ask_float(prompt):
    while True:
        text = input(prompt).strip()
        try:
            return float(text)
        except ValueError:
            print("Type a number, like 199.5")


def ask_yes(prompt):
    return input(prompt + " [y/N] ").strip().lower().startswith("y")


def save(kind, text):
    os.makedirs(RESULTS_DIR, exist_ok=True)
    stamp = datetime.datetime.now().strftime("%Y-%m-%d-%H%M")
    path = os.path.join(RESULTS_DIR, "%s-%s.txt" % (kind, stamp))
    with open(path, "w") as handle:
        handle.write(text + "\n")
    print("Saved to %s" % path)


# ---------------------------------------------------------------------------
# Commands
# ---------------------------------------------------------------------------

def cmd_settings(driver, args):
    failed = 0
    for line in read_settings(args.file):
        try:
            send(driver, line)
            print("ok    " + line)
        except ControllerError as error:
            failed += 1
            print("FAIL  %s  (%s)" % (line, error))
    print("All settings sent." if not failed else "%d settings failed." % failed)


def cmd_status(driver, args):
    while True:
        line = raw_status(driver)
        report = parse_status(line)
        if report is None:
            print("No status report. Is this really GRBL, at 115200 baud?")
        else:
            pins = [PIN_NAMES.get(pin, pin) for pin in pressed_pins(line)]
            print("%-6s position %s   pressed: %s"
                  % (report["state"], report["wpos"] or report["mpos"],
                     ", ".join(pins) or "nothing"))
            if report["state"] == "Alarm" and not args.watch:
                print("Alarm right after power-up is normal with homing on. "
                      "The moving commands home or unlock first.")
        if not args.watch:
            return
        time.sleep(0.5)


def jog(driver, step_mm=5.0, drag=False):
    """Keyboard jogging. Returns where the carriage ended up."""
    print("Jog: w/s = +Y/-Y, d/a = +X/-X (\"ddd\" = three steps), a number = new "
          "step size in mm, Enter on its own = done.")
    if drag:
        print("The magnet is ON while jogging, so the piece comes along.")
    keys = {"w": (0, 1), "s": (0, -1), "d": (1, 0), "a": (-1, 0)}
    while True:
        x_mm, y_mm = driver.position()
        command = input("[x %.2f, y %.2f]  step %.2f mm > "
                        % (x_mm, y_mm, step_mm)).strip().lower()
        if not command:
            return driver.position()
        try:
            step_mm = abs(float(command))
            continue
        except ValueError:
            pass
        moves = [keys[char] for char in command if char in keys]
        if not moves:
            print("Use w, a, s, d, a number, or Enter.")
            continue
        move_to(driver,
                x_mm + step_mm * sum(dx for dx, _dy in moves),
                y_mm + step_mm * sum(dy for _dx, dy in moves),
                drag=drag)


def cmd_jog(driver, args):
    if args.home:
        home(driver)
    else:
        unlock(driver)
    jog(driver)


def cmd_steps(driver, args):
    unlock(driver)
    print("First jog to a spot with at least %.0f mm of room in +%s."
          % (args.distance, args.axis.upper()))
    x0, y0 = jog(driver)
    input("Mark where the carriage is now (tape on the rail, or zero the "
          "calipers), then press Enter to move %.0f mm." % args.distance)
    if args.axis == "x":
        move_to(driver, x0 + args.distance, y0)
    else:
        move_to(driver, x0, y0 + args.distance)
    measured = ask_float("How far did it really move, in mm? ")
    new = new_steps_per_mm(args.current, args.distance, measured)
    print("\nSteps/mm: %.3f -> %.3f" % (args.current, new))
    print("Do X and Y both. Same pulleys on both motors, so they should agree "
          "within about 1%; if not, check the belt tension.")
    print("Then set STEPS_PER_MM = %.3f in config.py and $100/$101 in "
          "hardware/grbl-settings.txt." % new)
    if ask_yes("Send $100=%.3f and $101=%.3f to GRBL now?" % (new, new)):
        send(driver, "$100=%.3f" % new)
        send(driver, "$101=%.3f" % new)
    move_to(driver, x0, y0)


def cmd_offset(driver, args):
    home(driver)
    move_to(driver, 0.0, 0.0)
    print("\nPut a piece on the centre mark of a1. The magnet turns on at the "
          "first jog and the piece follows the carriage. Jog in 1 mm steps "
          "(then 0.2) until the piece sits dead centre on a1.")
    at = jog(driver, step_mm=1.0, drag=True)
    driver.set_magnet(False)
    old = (config.HOMING_OFFSET_X_MM, config.HOMING_OFFSET_Y_MM)
    new = new_homing_offset(old, at)
    text = ("Centre of a1 read as (%.2f, %.2f). In config.py set:\n"
            "HOMING_OFFSET_X_MM = %.2f\nHOMING_OFFSET_Y_MM = %.2f\n"
            "Run offset again afterwards: a1 should then read about (0, 0)."
            % (at[0], at[1], new[0], new[1]))
    print("\n" + text)
    save("homing-offset", text)


def cmd_repeat(driver, args):
    print("Each trial resets the controller, homes, and stops on a1. Measure "
          "the carriage against the same fixed mark with the same tool every "
          "time. Type x and y in mm, or one number for one axis; Enter skips.")
    readings = []
    for trial in range(1, args.trials + 1):
        driver.soft_reset()
        time.sleep(1.0)     # let GRBL finish rebooting before it hears $H
        home(driver)
        move_to(driver, 0.0, 0.0)
        text = input("Trial %d/%d reading: " % (trial, args.trials)).strip()
        if not text:
            continue
        try:
            reading = tuple(float(part) for part in text.replace(",", " ").split())
        except ValueError:
            print("Not a number, skipped.")
            continue
        if readings and len(reading) != len(readings[0]):
            print("Use the same number of values every trial; skipped.")
            continue
        readings.append(reading)
    text = repeat_summary(readings)
    print("\n" + text)
    save("homing-repeat", text)


def cmd_move(driver, args):
    board = chess.Board(args.fen) if args.fen else chess.Board()
    moves = [chess.Move.from_uci(text) for text in args.moves]
    home(driver)
    run_plan(driver, planner.plan_home(driver.position()))
    times = []
    for _round in range(args.repeat):
        for move in moves:
            piece = board.piece_at(move.from_square)
            if piece is None:
                sys.exit("No piece on %s in this position."
                         % chess.square_name(move.from_square))
            # Bench moves ignore whose turn it is, so g1f3 f3g1 can run
            # out and back as many times as the test needs.
            board.turn = piece.color
            print("%s:" % move.uci())
            started = time.monotonic()
            run_plan(driver, planner.plan_move(board, move, start_xy=driver.position()))
            times.append(time.monotonic() - started)
            print("  took %.1f s" % times[-1])
            board.push(move)
    worst = max(times)
    text = ("%d moves, average %.1f s, slowest %.1f s. Requirement 1 (under "
            "%.0f s): %s\n(Time runs from the start of the plan to parked; the "
            "engine's 0.5 s comes on top in a real game.)"
            % (len(times), sum(times) / len(times), worst, MOVE_LIMIT_S,
               "PASS" if worst + config.ENGINE_TIME_LIMIT_S < MOVE_LIMIT_S else "FAIL"))
    print("\n" + text)
    save("moves", text)


def cmd_magnet(driver, args):
    unlock(driver)
    print("Magnet ON for %.0f minutes. Check the temperature every couple of "
          "minutes (finger test or thermometer). Ctrl+C turns it off early."
          % args.minutes)
    driver.set_magnet(True)
    started = time.monotonic()
    try:
        while True:
            elapsed = time.monotonic() - started
            if elapsed >= args.minutes * 60:
                break
            print("  on for %d:%02d" % (elapsed // 60, elapsed % 60))
            time.sleep(30)
    finally:
        driver.set_magnet(False)
        print("Magnet OFF.")


def main(argv=None):
    parser = argparse.ArgumentParser(description=__doc__.split("\n")[0])
    parser.add_argument("--port", default=None,
                        help="serial port (default: config.SERIAL_PORT)")
    commands = parser.add_subparsers(dest="command")
    commands.required = True

    p = commands.add_parser("settings", help="send a GRBL settings file")
    p.add_argument("file", nargs="?", default=SETTINGS_FILE)
    p.set_defaults(run=cmd_settings)

    p = commands.add_parser("status", help="state, position, pressed switches")
    p.add_argument("--watch", action="store_true", help="keep checking twice a second")
    p.set_defaults(run=cmd_status)

    p = commands.add_parser("jog", help="drive the carriage from the keyboard")
    p.add_argument("--home", action="store_true", help="home first")
    p.set_defaults(run=cmd_jog)

    p = commands.add_parser("steps", help="steps/mm calibration")
    p.add_argument("axis", choices=("x", "y"))
    p.add_argument("--distance", type=float, default=200.0)
    p.add_argument("--current", type=float, default=config.STEPS_PER_MM,
                   help="steps/mm GRBL has now (default: config.STEPS_PER_MM)")
    p.set_defaults(run=cmd_steps)

    p = commands.add_parser("offset", help="measure the homing offset")
    p.set_defaults(run=cmd_offset)

    p = commands.add_parser("repeat", help="homing repeatability, requirement 5")
    p.add_argument("--trials", type=int, default=30)
    p.set_defaults(run=cmd_repeat)

    p = commands.add_parser("move", help="drag pieces with the real planner")
    p.add_argument("moves", nargs="+", help="moves like e2e4 g1f3")
    p.add_argument("--fen", default=None, help="start position (default: normal start)")
    p.add_argument("--repeat", type=int, default=1, help="run the move list this many times")
    p.set_defaults(run=cmd_move)

    p = commands.add_parser("magnet", help="magnet on for a while: heat test")
    p.add_argument("minutes", type=float, nargs="?", default=10.0)
    p.set_defaults(run=cmd_magnet)

    args = parser.parse_args(argv)
    driver = connect(args.port)
    try:
        args.run(driver, args)
    except KeyboardInterrupt:
        print("\nStopped.")
    except MotionError as error:
        print("\nMotion error: %s" % error)
    finally:
        driver.close()      # turns the magnet off first


if __name__ == "__main__":
    main()
