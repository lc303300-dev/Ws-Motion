# Caption Styling

## Use For

talking-head clips, podcasts and tutorials that need readable or more energetic captions.

## Look

| Element | Starting value |
| --- | --- |
| Clean | Sentence case, Inter 600 at about 40 px, white with a soft shadow; spoken words full, upcoming ones at 30% |
| Pop | Uppercase condensed (e.g. Anton) at 70–80 px, black outline, two or three words at a time, active word #FFE14D |
| Marker | Poppins 800 at about 56 px, two words at a time, key word on a #FF6B4A box |
| Position | Lower third over the chest, clear of face, mouth and platform UI |
| Picker | A small panel with one live sample per style so the user can choose |

## Motion

- Time every word from the transcript; a word appears on its first frame of speech.
- Pop: the active word scales from 70% to 100% with a short overshoot (about 180 ms).
- Marker: the box wipes left to right behind the key word in about 200 ms.
- Change chunks on phrase boundaries, never mid-phrase.

## Inputs

Required: the creator's recording and a word-timed transcript. Optional: brand fonts and colours, a list of key words to emphasise, the target platform.

## Avoid

Captions that paraphrase the speech, more than one emphasis colour, captions over the face, chunks longer than the line width.

## Review

Captions match the audio word for word; timing is within ±2 frames; nothing covers the face; the chosen style stays consistent across the video.

OpenMotion · skills/openmotion-caption-styling/SKILL.md · Apache-2.0
