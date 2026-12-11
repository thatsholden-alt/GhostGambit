# GhostGambit
Automatic Chess Board, for High School Project FHS

A wooden chess board that moves its own pieces. An electromagnet on a CoreXY
gantry under the board slides under a piece and drags it along the lines
between squares. A Raspberry Pi runs the chess rules (python-chess) and the
computer opponent (Fairy-Stockfish), and an Arduino running GRBL drives the
motors.

## Status

The board's Python software runs on a laptop with fake hardware, so it can be
built and tested before the gantry exists. The screen (`ui/`) and the simulator
(`sim/`) are not written yet.

## Run the checks

```
pip install python-chess pytest
python -m pytest tests
```

## Set up the Pi

About 30 minutes, most of it waiting on downloads. You need a Raspberry Pi 5,
its 27 W USB-C supply, a microSD card (16 GB or more) and Wi-Fi.

1. On a laptop, open Raspberry Pi Imager. Pick Raspberry Pi 5, then
   Raspberry Pi OS (64-bit). Under the settings (gear or "Edit settings"):
   hostname `ghostgambit`, a username and password, your Wi-Fi, and turn on SSH.
   Write the card, put it in the Pi and power it on.
2. From the laptop, log in: `ssh <username>@ghostgambit.local`
3. Install what the board needs:
   ```
   sudo apt update && sudo apt full-upgrade -y
   sudo apt install -y git fairy-stockfish python3-chess python3-serial python3-pytest
   ```
   gpiozero (for the sensors) already comes with Raspberry Pi OS and works on
   the Pi 5.
4. Turn on I2C for the LCD: `sudo raspi-config nonint do_i2c 0`
5. Check the Pi lets you use the USB serial port and the GPIO pins: `groups`
   must list `dialout` and `gpio`. If not:
   `sudo usermod -aG dialout,gpio $USER`, then log out and back in.
6. Get the code and run the checks:
   ```
   git clone https://github.com/thatsholden-alt/GhostGambit
   cd GhostGambit
   python3 -m pytest tests
   ```
   Every check passing proves the code runs on the Pi.
7. Check the engine is where `config.py` looks (`ENGINE_PATH`):
   `ls /usr/games/fairy-stockfish`. If apt could not find fairy-stockfish,
   build it instead (about 10 minutes on a Pi 5):
   ```
   git clone https://github.com/fairy-stockfish/Fairy-Stockfish
   cd Fairy-Stockfish/src
   make -j4 build ARCH=armv8
   sudo cp stockfish /usr/games/fairy-stockfish
   ```

Then wire and test the hardware with
[hardware/BRING-UP-CHECKLIST.md](hardware/BRING-UP-CHECKLIST.md), starting at
step 2.

## What's where

| Path | Job |
|---|---|
| `state_machine.py` | Runs a whole game, one step at a time |
| `config.py` | Every physical number in one place |
| `game/` | Chess rules for the physical board, difficulty levels, game clock |
| `motion/` | CoreXY math, routes between squares, the GRBL motor driver |
| `sensing/` | Reading the square sensors and working out the human's move |
| `tests/` | Automated checks |
| `tools/` | Bench tests for the real hardware: `scan_test` (sensors), `gantry` (GRBL setup, calibration, moves) |
| `hardware/` | Wiring sheet, reed switch template, cable routing and cut list, GRBL settings, and the bring-up checklist |
