# Huddle — Design System

Mode: **inspired by** `granola.ai` (see `.superdesign/website/granola.ai/design.md`).
Granola's extracted DNA is a marketing-site system: 110–160px display type, 128px
section padding, full-bleed inversion bands. Huddle is a working app for reading
long transcripts. What carries over is the *language*, not the scale:

- hairline rules instead of cards (no elevation, no glass, no shadow)
- one rationed accent, spent in exactly one place
- a three-stop neutral ink ramp doing all hierarchy work
- warm off-white surfaces, light-mode default
- print/editorial calm rather than dashboard density

What is deliberately **not** carried over: the marketing type scale, the olive
full-bleed band, the collage hero, and the absence of a numeral face. Granola's
site has no data points; Huddle is made of them.

---

## Product context

Huddle turns a messy meeting recording into a clean, speaker-labeled transcript
and a recap of decisions and action items. Audience: someone who ran the meeting
and needs to send notes within a few minutes of it ending. The bar: notes you
would forward without editing.

**Key screens** — upload → transcript → recap, plus live captions.
**JTBD** — "I just finished a call. Give me something I can send."

### The screen this system is built for

The transcript view. It is a long document of timed speech, and the design
problem is making it read like a calm document rather than a data dump, while
keeping every line clickable back to the audio.

## Signature element — the time rule

A single hairline runs the full height of the transcript's left edge: the
meeting's timeline, rendered literally. Speaker turns hang off it. Timestamps sit
on it in the mono face. The olive accent appears on this rule and nowhere else —
as the playhead, a filled dot riding the line, with the active turn's text at
full ink and everything else one step down the ramp.

This encodes something true (when each thing was said, and where you are in it)
rather than decorating. It is the one memorable thing; everything around it stays
quiet. Do not add a second accent, a second bold gesture, or card elevation
anywhere in this design.

## Color

Light is the default. Dark is a real second theme, not an inversion band.

```
--bg              #FFFFFF      page
--surface         #F7F7F2      secondary panels, the clean-read tab, input wells
--surface-sunk    #F1F0E9      hover rows, inactive tab
--ink             #0E0F0C      primary text, active speaker turn
--ink-body        #292929      body transcript text
--ink-muted       #72726E      timestamps, speaker labels, captions, metadata
--rule            #DEDEDE      every hairline, including the time rule
--rule-strong     #C7C7C0      section dividers
--accent          #5B6F00      playhead, primary button fill, focus ring
--accent-soft     #B2C248      accent at low emphasis (active-tab underline)
--accent-wash     rgba(98,90,34,0.06)   selected row, utility CTA fill
--warn            #8A5A00      the >3-speaker confidence notice (see Honesty)
```

Dark theme:

```
--bg              #17170F      --surface       #1F1F17
--surface-sunk    #26261C      --ink           #FCFCF8
--ink-body        #E2E2D8      --ink-muted     #9E9E92
--rule            #34342A      --rule-strong   #44443A
--accent          #B2C248      --accent-soft   #5B6F00
--accent-wash     rgba(178,194,72,0.10)
--warn            #D9A441
```

Accent discipline: the accent may appear on the playhead, the primary action, and
the focus ring. Nowhere else — no accent borders, no accent text, no accent
icons, no gradients anywhere in either theme.

## Typography

Three roles, three faces. The mono face is an addition to Granola's system,
required because this product is full of timestamps and durations.

- **Display — Zilla Slab.** Warm slab serif. Meeting titles and recap section
  headings only. Never inside the transcript body.
- **Body — Instrument Sans.** Every functional surface: transcript text, labels,
  buttons, nav.
- **Data — IBM Plex Mono.** Timestamps, durations, speaker keys, token counts.
  Always `font-variant-numeric: tabular-nums` so timestamps align down the rule.

```
display-lg   Zilla Slab       28px / 1.15  / -0.4px   meeting title
display-md   Zilla Slab       20px / 1.2   / -0.2px   recap section heading
body-lg      Instrument Sans  16px / 1.6              transcript text
body-md      Instrument Sans  14px / 1.5               UI, buttons, controls
label        Instrument Sans  12px / 1.3   / 0.02em   speaker labels, uppercase
data-sm      IBM Plex Mono    12px / 1.2              timestamps
```

Transcript body at 16px/1.6 is a reading setting, not a UI setting. Do not
compress it to fit more on screen — density is not the goal, readability is.

## Layout & spacing

8px base. Gaps: 8 / 12 / 16 / 24 / 32. App padding 24px, never the site's 128px.

Transcript column caps at **68ch** — a reading measure, not a full-width table.
The time rule sits in a 76px left gutter; the transcript column sits beside it.
Recap and transcript share the measure so they feel like one document.

Radius: 4px on controls and panels, 9999px on pills. Nothing else.

## Components

- **Speaker turn** — the atomic unit. A label row (speaker name, uppercase 12px,
  muted) plus timestamp in mono on the rule, then the text at 16px/1.6.
  Separated from the next turn by whitespace, *not* a card, box, or shadow.
  Hover: `--surface-sunk` on the row. Active: text steps to `--ink`, playhead dot
  fills on the rule.
- **Speaker identity** — carried by the label plus a 2px accent-neutral tick on
  the rule per speaker, differentiated by ink step, not by hue. Do not assign each
  speaker a color; that fights the rationed accent and breaks at 8 speakers.
- **Tabs (Transcript / Clean read)** — text tabs with a 2px `--accent-soft`
  underline on the active one. No pill background, no card.
- **Buttons** — pill, 36px utility / 44px primary. Primary: `--accent` fill,
  `#FCFCF8` text. Secondary: transparent with a `--rule` hairline. No shadow.
- **Notice** — a hairline-ruled row with `--warn` text, no fill, no icon badge.
- **Job progress** — a hairline determinate bar on the rule itself, not a spinner.

## Motion

`all 0.15s cubic-bezier(0.4,0,0.2,1)` for hover and press. `0.3s` for larger
surface cross-fades. Popovers enter with a short slide-plus-fade, never a scale
bounce. The playhead moves continuously, never in steps.

No scroll-triggered reveals — this is a document you read, not a page you scroll
through for effect. Respect `prefers-reduced-motion`: the playhead stops
animating and jumps.

## Honesty requirements (these are product constraints, not decoration)

The API imposes limits the UI must state plainly rather than paper over:

1. **The clean read has no speaker labels and no timestamps.** It is a separate
   API pass whose text does not align with the structured one. Render it as
   plain prose in a separate tab. Never show speaker chips or clickable
   timestamps there, and never imply the two views are the same text.
2. **Above 3 speakers, diarization is experimental.** Show a `--warn` notice
   inline near the labels saying so. Do not hide it in a tooltip.
3. **Live captions have no speaker labels at all.** The live view shows
   unlabeled rolling text. Do not render empty speaker slots or a disabled
   toggle implying the feature exists there.
4. **Transcription is a job, not a request.** Progress is real state with a real
   percentage. A failed job shows its reason in the interface's voice.

## Copy

Sentence case. Active voice. An action keeps its name through the whole flow.
Name things by what the user controls: "Rename speaker", not "Update diarization
label". Empty states invite an action. Errors say what happened and what to do,
and never apologize.
