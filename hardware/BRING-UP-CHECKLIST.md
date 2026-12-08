# Bring-up checklist

Work through this in order once the parts arrive. Each step says how you know
it worked. The test tools save their results in `test-results/` with the date,
ready to paste into the periodic report.

Wiring for every step is in [wiring.html](wiring.html). Open it in a browser
and print it.

**Have on hand:** multimeter, calipers, ruler, masking tape, a Raspberry Pi 5
running Raspberry Pi OS, the 12 V supply, and one chess piece with its magnet.

## 1. Pi software (no hardware yet)

- [ ] `git clone https://github.com/thatsholden-alt/GhostGambit` and `cd GhostGambit`
- [ ] `sudo apt install fairy-stockfish python3-chess python3-serial python3-pytest`
      (gpiozero is already part of Raspberry Pi OS)
- [ ] `python -m pytest tests` passes. That proves the code runs on the Pi.

## 2. GRBL on the Nano, built for CoreXY

- [ ] Download GRBL 1.1h from https://github.com/gnea/grbl (Code, Download ZIP).
- [ ] Copy its inner `grbl` folder (the one holding `config.h`) into
      `Documents/Arduino/libraries/`.
- [ ] In that `config.h`, remove the `//` in front of `#define COREXY`, and
      replace the two `HOMING_CYCLE` lines with:
      ```c
      #define HOMING_CYCLE_0 (1<<X_AXIS)
      #define HOMING_CYCLE_1 (1<<Y_AXIS)
      ```
      GRBL's default homes Z first and X with Y together. CoreXY has to home X
      and Y one at a time.
- [ ] Arduino IDE: File, Examples, grbl, grblUpload. Board: Arduino Nano.
      If the upload fails, set Processor to "ATmega328P (Old Bootloader)".
- [ ] Plug the Nano into the Pi. `ls /dev/ttyUSB*` shows `/dev/ttyUSB0`.
- [ ] `python -m tools.gantry settings` ends with "All settings sent."
- [ ] `python -m tools.gantry status` shows `Alarm` (normal at power-up with
      homing on) or `Idle`.

## 3. Drivers and motors (12 V off until a step says on)

- [ ] Wire both A4988s from the wiring sheet: MS1-MS3 to 5 V, RESET jumpered to
      SLEEP, 100 µF capacitor across VMOT and GND at each driver.
- [ ] Find each motor's two coils: about 34 Ω between the two wires of a coil,
      nothing between coils.
- [ ] Current limit, motors unplugged: 12 V on, measure between the trim pot
      and GND, turn it to 0.19 V (sense resistors marked R068; 0.14 V if they
      say R050). 12 V off.
- [ ] Plug the motors in, then 12 V on.

## 4. First moves and motor directions

- [ ] Clear the frame, then `python -m tools.gantry jog`. Type `d` (5 mm toward
      the h file), then `w` (5 mm toward rank 8).
- [ ] If a move goes the wrong way, find the row below, change `$3` in
      `hardware/grbl-settings.txt`, and run `python -m tools.gantry settings`
      again:

| What you see | Cause | Fix |
|---|---|---|
| `d` moves along the ranks instead of the files | one motor turns backwards | set `$3=1`; if X and Y then both run backwards, set `$3=2` |
| `d` and `w` both run backwards | both motors backwards | `$3=3` |
| `d` right, `w` backwards | motors A and B swapped | 12 V off, swap the two motor plugs between the drivers |
| `d` backwards, `w` right | swapped and both backwards | swap the motor plugs and set `$3=3` |

## 5. Limit switches and homing

- [ ] `python -m tools.gantry status --watch`, then press each switch by hand:
      it shows "pressed: X limit switch", then Y. Ctrl+C to stop.
- [ ] Jog the carriage to the middle, then `python -m tools.gantry jog --home`
      with a hand on the 12 V switch. It should run to the a1 corner, touch
      each switch, back off 2 mm and touch again slowly.
- [ ] If X runs away from its switch, set `$23=2`; if Y does, `$23=1`.

## 6. Calibration (open questions 6 and 7, requirement 5)

- [ ] `python -m tools.gantry steps x`, then `steps y`. Put the new number in
      `config.py` (`STEPS_PER_MM`) and in `$100`/`$101` of the settings file.
- [ ] `python -m tools.gantry offset`. Put both numbers in `config.py`, run it
      again, and a1 should read about (0, 0).
- [ ] Requirement 5: `python -m tools.gantry repeat` (30 trials). PASS means
      every trial is within 1 mm of every other.
- [ ] Max travel: home, jog to the far corner, read the position. Put it in
      `$130`/`$131`, then turn soft limits on with `$20=1`.

## 7. Electromagnet

- [ ] Before the magnet is connected: `python -m tools.gantry magnet 1` and
      measure Nano A3 with the multimeter: about 5 V while on, 0 V after.
- [ ] Connect the magnet and run `magnet 1` again: a piece sticks to the
      carriage through the board top. If the piece is pushed away instead,
      swap the magnet's two wires.
- [ ] Heat test: `python -m tools.gantry magnet 10`. Write down the temperature
      every 2 minutes. A game only holds it on a few seconds per move, so 10
      minutes straight is the hard case.

## 8. Reed switches (mock-up: mux 0, 16 switches)

- [ ] Wire one switch to mux 0, C0 and run `python -m tools.scan_test live --mockup`.
      Slide a piece over it and note where it triggers every time. Put that
      distance into "Switch offset" in [reed-template.html](reed-template.html)
      and print the sheets at 100%.
- [ ] Glue all 16 on the template and wire them. In `live`, putting a piece down
      and lifting it moves the `#` on the grid.
- [ ] `python -m tools.scan_test walk --mockup`. Fix every square it lists and
      run it again until it says 16 of 16 OK.
- [ ] `python -m tools.scan_test reliability --mockup`: a practice run of
      requirement 4.

On the full board, run the same three without `--mockup`: 64 of 64 in `walk`,
then requirement 4 with the starting position and 200 reads.

## 9. Moving real pieces

- [ ] Mock-up only: set `PARK_X_MM = 1.5 * SQUARE_MM` in `config.py`, so the
      park spot is inside the 4 x 4 frame. Set it back to `3.5 * SQUARE_MM`
      for the full board.
- [ ] Set up a1-d2 and run `python -m tools.gantry move b1c3 c3b1 --repeat 10`:
      the knight goes out of a full back rank and back. No neighbour may move.
- [ ] After a move, measure from the piece centre to the square centre with
      calipers (requirement 2: within 3 mm).
- [ ] The tool prints each move's time. Requirement 1 is under 7 s, counting
      the engine's half second.

On the full board, `python -m tools.gantry move g1f3 f3g1 --repeat 10` is the
requirement 3 test: 20 knight moves in a row with nothing displaced.
