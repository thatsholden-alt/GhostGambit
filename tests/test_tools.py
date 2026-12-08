"""Checks for the bench tools in tools/. Only the parts that do not need a Pi,
a Nano or a person at the keyboard: square naming, judging a walk step,
scoring reads, the calibration arithmetic, and the GRBL settings file.

    python -m pytest tests/test_tools.py -q
"""

import os
import re

import chess

import config
from sensing import occupancy
from tools import gantry, scan_test


# --- scan_test ---------------------------------------------------------------

def test_full_board_bits_match_python_chess_numbering():
    for square in chess.SQUARES:
        name = chess.square_name(square)
        assert scan_test.bit_for_name(name, 8) == square
        assert scan_test.square_name(square, 8) == name


def test_mockup_channel_order_is_a1_b1_c1_d1_then_a2():
    names = [scan_test.square_name(channel, 4) for channel in range(16)]
    assert names[:5] == ["a1", "b1", "c1", "d1", "a2"]
    assert names[-1] == "d4"


def test_start_setup_matches_the_real_starting_position():
    assert (scan_test.expected_mask("start", 8)
            == occupancy.occupancy_from_board(chess.Board()))
    assert scan_test.names_in(scan_test.expected_mask("start", 4), 4) == [
        "a1", "b1", "c1", "d1", "a2", "b2", "c2", "d2"]


def test_custom_setup_and_bad_square_names():
    assert scan_test.expected_mask("a1, c3", 8) == (1 << chess.A1) | (1 << chess.C3)
    for bad in ("e1", "a5", "z9", "a"):
        try:
            scan_test.bit_for_name(bad, 4)
        except ValueError:
            continue
        raise AssertionError("%r should not be a mock-up square" % bad)


def test_render_puts_rank_1_at_the_bottom():
    lines = scan_test.render(1 << chess.A1, 8).splitlines()
    assert lines[0].split() == list("abcdefgh")
    assert lines[-1] == "1  # . . . . . . ."
    assert lines[1].startswith("8  .")


def test_judge_square_names_every_kind_of_wiring_fault():
    a1, b1 = chess.A1, chess.B1
    assert scan_test.judge_square(a1, 1 << a1, 8) == ("ok", [])
    assert scan_test.judge_square(a1, 1 << b1, 8) == ("swapped", ["b1"])
    assert scan_test.judge_square(a1, (1 << a1) | (1 << b1), 8) == ("extra", ["b1"])
    assert scan_test.judge_square(a1, 0, 8) == ("dead", [])


def test_walk_summary_lists_only_the_problems():
    results = [("a1", "ok", []), ("b1", "swapped", ["c1"]), ("c1", "dead", [])]
    text = scan_test.walk_summary(1 << 3, results, 4)
    assert "1 of 3 squares OK" in text
    assert "EMPTY board: d1" in text
    assert "b1: lit up as c1" in text and "c1: nothing lit up" in text
    assert "a1" not in text.split("\n", 1)[1]


def test_reliability_scoring_and_the_99_percent_line():
    expected = scan_test.expected_mask("start", 8)
    reads = [expected] * 198 + [expected ^ (1 << chess.E2)] * 2
    exact, misses = scan_test.score_reads(reads, expected)
    assert exact == 198 and misses == {chess.E2: 2}
    assert "PASS" in scan_test.reliability_summary(exact, 200, misses, 8)
    assert "FAIL" in scan_test.reliability_summary(197, 200, misses, 8)


# --- gantry ------------------------------------------------------------------

def test_settings_file_is_valid_grbl():
    path = os.path.join(os.path.dirname(__file__), "..", "hardware", "grbl-settings.txt")
    lines = gantry.read_settings(path)
    assert all(re.match(r"^\$\d+=-?\d+(\.\d+)?$", line) for line in lines), lines
    settings = dict(line[1:].split("=") for line in lines)
    assert float(settings["100"]) == config.STEPS_PER_MM == float(settings["101"])
    assert settings["22"] == "1"            # homing on: driver.home() sends $H
    assert settings["10"] == "1"            # the driver copes with MPos reports


def test_pressed_pins_reads_the_pn_field():
    assert gantry.pressed_pins("<Idle|MPos:0.000,0.000,0.000|FS:0,0|Pn:XY>") == ["X", "Y"]
    assert gantry.pressed_pins("<Alarm|MPos:0.000,0.000,0.000|FS:0,0>") == []
    assert gantry.pressed_pins(None) == []


def test_steps_per_mm_scales_by_how_far_it_really_went():
    assert gantry.new_steps_per_mm(80.0, 200.0, 200.0) == 80.0
    # Told 200, went 202: each step goes too far, so fewer steps per mm.
    assert round(gantry.new_steps_per_mm(80.0, 200.0, 202.0), 3) == 79.208


def test_homing_offset_moves_a1_to_zero():
    # a1's centre read as (3.5, -1.25), so the switches are really 3.5 mm
    # further left and 1.25 mm further up than we said.
    assert gantry.new_homing_offset((0.0, 0.0), (3.5, -1.25)) == (-3.5, 1.25)
    assert gantry.new_homing_offset((-2.0, -2.0), (0.5, 0.5)) == (-2.5, -2.5)


def test_repeat_summary_passes_at_1_mm_and_fails_beyond():
    assert "PASS" in gantry.repeat_summary([(10.0, 5.0), (10.6, 5.9), (10.2, 5.2)])
    assert "FAIL" in gantry.repeat_summary([(10.0,), (11.2,)])
    assert "no readings" in gantry.repeat_summary([])
