# Cable routing and cut list

Where every wire goes inside the box, and how long to cut it. It uses the
parts on the Materials List: one 8-wire ribbon per rank, the 22 AWG hookup
wire kit (6 colours, 13 ft each), the Dupont jumpers (20 cm) and the three
50 x 100 mm prototyping boards. Pins are on [wiring.html](wiring.html).

## Where things sit (top view, White at the bottom)

```
                         back wall
 +-----------------------------------------------------------+
 | [motor board]   motors and 12 V come in here              |
 |  Nano, A4988 x2,                                          |
 |  TIP120                                                   |
 |                 +---------------------------+             |
 | [mux board B]   | rank 8                    |   capture   |
 |  mux 3, mux 2   | ...                       |   strip     |
 |                 |    board, 16 in           |             |
 | [mux board A]   | ...                       |             |
 |  mux 1, mux 0   | rank 1                    |             |
 |                 +---------------------------+             |
 | [Pi]          a1 corner: both limit switches              |
 +-----------------------------------------------------------+
            front: LCD and end-turn button
```

- **Sensor side is the left (a-file) side.** The capture strip is on the right
  and the park spot is at the front, so the left is the one side the carriage
  never needs.
- **The Pi sits at the front left**, next to the LCD and the mux boards, so
  20 cm jumpers reach both.
- **The motor board sits at the back left**, near the motors and the 12 V
  input, so the noisy motor wires stay at the back.

## The sensor layer: lanes alternate ribbon, ground, ribbon, ground

Each reed switch runs up-down (toward rank 8), under its square. One leg points
at a ribbon lane, the other at a ground lane:

| Lane (the line between ranks) | Carries |
|---|---|
| Front edge (below rank 1) | Ground bus for rank 1 |
| Between 1 and 2 | Ribbons for ranks 1 and 2, side by side (mux 0) |
| Between 2 and 3 | Ground bus for ranks 2 and 3 |
| Between 3 and 4 | Ribbons for ranks 3 and 4 (mux 1) |
| Between 4 and 5 | Ground bus for ranks 4 and 5 |
| Between 5 and 6 | Ribbons for ranks 5 and 6 (mux 2) |
| Between 6 and 7 | Ground bus for ranks 6 and 7 |
| Between 7 and 8 | Ribbons for ranks 7 and 8 (mux 3) |
| Back edge (above rank 8) | Ground bus for rank 8 |

So only 5 ground wires serve all 64 switches, and every switch leg is about
half a square (25 mm) from the wire it solders to.

**In each ribbon, wire 1 (the striped one) goes to the a-file square**, wire 2
to b, and so on to wire 8 on h. Peel each wire off the ribbon at its own square
and cut off what is left past it. At the mux, wire 1 of rank 1 goes to C0,
wire 8 to C7, and rank 2 continues on C8 to C15 (square = mux x 16 + channel,
the same rule as the code).

**Ground buses:** strip a 5 mm window of insulation at each square and solder
the switch's other leg there. All 5 buses join at the mux board's GND.

## Cut list

| Run | Wire | Pieces | Cut each | Total |
|---|---|---|---|---|
| Rank wires | 8-wire ribbon | 8 | 22 in (56 cm) | 14.7 ft |
| Sensor ground buses | 22 AWG green | 5 | 21 in (53 cm) | 8.8 ft |
| Mux boards: SIG x4 and the S0-S3 bus | 22 AWG blue | 12 | 4-10 in | about 7 ft |
| Mux boards: 3.3 V | 22 AWG white | 4 | 4 in | 1.3 ft |
| Mux boards: GND (joins the 5 buses) | 22 AWG green | 4 | 4 in | 1.3 ft |
| Mux board A header to Pi | Dupont F-F, 20 cm | 10 | as is | |
| Pi to LCD | Dupont F-F, 20 cm | 4 | as is | |
| Limit switches to Nano (NO) | 22 AWG yellow | 2 | 22 in (56 cm) | 3.7 ft |
| Limit switches to Nano (COM) | 22 AWG black | 2 | 22 in (56 cm) | 3.7 ft |
| Magnet + (12 V) | 22 AWG red | 1 | 34 in (86 cm) | 2.8 ft |
| Magnet − (to TIP120) | 22 AWG yellow | 1 | 34 in (86 cm) | 2.8 ft |
| 12 V supply to the motor board | 22 AWG red + black | 2 | 8 in | 1.3 ft |
| Motors to drivers | the motors' own leads | 2 | | |
| Pi to Nano | USB cable | 1 | | |

**Kit check:** the busiest colour is green at about 10 ft of its 13 ft. The
whole job uses about 34 ft of the kit's 78 ft, so there is room for mistakes.

Where the lengths come from: the h-file square is 381 mm (15 in) from the
board's left edge, the mux boards sit about 3 in past that edge, plus 4 in to
bend over to the mux and solder. The magnet wire has to reach from the back
left to the far capture slot at the front right, about 25 in, plus slack.

## Rules

1. **Sensor wires stay at least 2 in (5 cm) from motor and magnet wires.**
   The stepper drivers switch current thousands of times a second, and a long
   sensor wire next to them picks it up as flicker. If two must cross, cross at
   a right angle.
2. **Keep everything flat in its lane groove until 2 in past the board edge.**
   The carriage runs right under the sensor layer and must never touch a wire.
3. **Twist each limit switch pair and the magnet pair** (about one twist per
   inch). It cancels most of the noise they pick up and give off.
4. **The magnet wire is the only one that moves.** Zip-tie it to the carriage
   and to an anchor on the frame at the back left, and leave the loop between
   them free.
5. **Label every ribbon with its rank** at both ends with masking tape before
   laying it.
6. **Never join 3.3 V and 5 V or 12 V.** The mux boards and Pi pins are
   3.3 V only. White is 3.3 V, red is 12 V, and nothing else uses those colours.

## Test it

1. `python -m tools.scan_test walk` with the gantry parked: every square OK.
   A "swapped" result usually means two ribbon wires went to the wrong
   channels.
2. `python -m tools.gantry jog` to all four corners and the far capture slot:
   the magnet loop never catches a belt or pulley, and nothing rubs.
3. `python -m tools.scan_test live` while the motors jog: no square changes.
   If one does, that wire is too close to a motor wire (rule 1).
