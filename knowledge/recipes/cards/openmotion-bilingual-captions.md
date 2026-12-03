# Bilingual Captions

## Use For

interviews, tutorials, lessons and creator talks that need the original words and a translation on screen together.

## Look

| Element | Starting value |
| --- | --- |
| Caption box | Dark panel rgba(14,18,16,.66), 16 px radius, centred in the bottom 15% safe area |
| Original line | Bold sans, white #FFFFFF, the word being spoken in #FFD45C |
| Translation | Same width, about 70% of the original size, light italic serif or the same sans in #D9E6DC |
| Layout | One line per language, about 42 characters each; use a font that covers both scripts |

## Motion

- The pair cuts in on the first word of the phrase; no fade longer than 150 ms.
- Word highlight on the original line follows the measured word timing, not an even spread.
- The translation fades up 120–250 ms after the original, so the eye reads top line first.
- Swap pairs on phrase boundaries with a 2–3 frame gap; clear the caption during silences over 1 s.

## Inputs

Required: the creator's recording, a word-timed transcript in the spoken language, and the target language (ask; do not guess it from the chat language). Optional: an approved translation or glossary, whether both languages share one style or get separate styles, Brandkit fonts.

## Avoid

Translating names or terms the glossary keeps; three-line captions; a translation that outlives its phrase; captions over the mouth.

## Review

Every pair is readable twice at 1× speed; the translation says what was said, not more; no missing glyphs; highlight lands on each spoken word (±3 frames).

OpenMotion · skills/openmotion-bilingual-captions/SKILL.md · Apache-2.0
