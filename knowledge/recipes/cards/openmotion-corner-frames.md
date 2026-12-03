# Corner Frames

## Use For

technical promos that point at one thing at a time: a dashboard, a metric, the logo.

## Look

| Element | Starting value |
| --- | --- |
| Background | Deep navy #0A1220 with a faint 40 px grid at 6% opacity |
| Brackets | Four L-shaped corners, 46 px arms, 4 px stroke, cyan #5BE0E6; a small mono label (TARGET 01, metric name) rides above the top-left corner |
| Type | Grotesk sans for headlines (700, 90–110 px); mono for labels and small data, tracked +12% |
| Accent | One signal colour, lime #B8F25C, used only for live states and the key change |
| Product | Dark UI card #101C2E with a 1 px border, chart line in the bracket colour |

## Motion

- Brackets start at the screen corners and slide in to frame the first headline (700 ms, expo in-out), each corner 30 ms after the last.
- Every new beat moves the same four brackets to the next target instead of cutting; the label text swaps halfway through the move.
- Zoom the product card 1.2× toward the key metric while the brackets tighten around it; count the number to its value over ~1 s.
- A soft scan line crosses the frame every few seconds; on the end card the corners flash the accent colour twice.

## Inputs

Required: product name, logo, 1–2 headline lines, one real metric with unit and source, a UI screenshot to rebuild. Optional: brand colours, call to action.

## Avoid

Framing more than one thing at once, metrics without a source, brackets drifting off the target, glow effects everywhere, more than one accent colour.

## Review

Brackets enclose each target with even padding; no text sits under a corner; the key number is legible for at least one second.

OpenMotion · skills/openmotion-corner-frames/SKILL.md · Apache-2.0
