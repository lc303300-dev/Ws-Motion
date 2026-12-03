# Storyboard To Motion

## Use For

product promos, launch films and feature explainers whose frames were approved as stills before animation.

## Look

| Element | Starting value |
| --- | --- |
| Settled frame | The approved storyboard frame itself: same layout, copy and crop |
| Palette | Taken from the storyboard or Brandkit; sample: navy #16223A, sun yellow #FFD54A, paper #EEF1FA |
| Type | The storyboard's display face for headlines and one text face for UI and body copy |
| Text | Headlines, numbers and labels stay live text so they can be edited later; never baked into images |

## Motion

- One composition per shot, placed in order. Do not merge the film into one composition.
- Each shot has three phases: enter 0.4–0.8 s, hold the exact storyboard state for at least 1.2 s, exit 0.3–0.5 s.
- Layers enter in reading order: background, headline, product proof, labels, accent; 80–120 ms stagger.
- Use one shared easing family for the whole film (fast-out entrances, ease-in exits).
- The next shot enters already moving in the direction the last one left, so no frame between shots is blank.

## Avoid

Animating before the stills are approved; simplifying product UI until it no longer explains the feature; idle drift, bounce or random rotation with no job; everything entering at once; an outgoing shot that fades to nothing on its last frame.

## Review

Freeze each hold and compare it to its storyboard frame; scrub every seam ±5 frames for blank or doubled frames; confirm each shot can be opened and edited on its own.

OpenMotion · skills/openmotion-storyboard-to-motion/SKILL.md · Apache-2.0
