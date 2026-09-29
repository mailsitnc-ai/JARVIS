# Manual alphabets

One file per alphabet. Adding one is writing a file — no code changes, no rebuild. JARVIS lists what
it finds here when you ask it *"what alphabets"*, and you pick one with *"fingerspell in BSL"* or
`jarvis config --set gestures.alphabet=bsl`.

## What a file says

```json
{
  "name": "ASL",
  "language": "American Sign Language",
  "hands": 1,
  "note": "Anything the reader should know, including what is NOT covered.",
  "letters": { "A": { ... }, "B": { ... } }
}
```

A letter is a set of conditions. Every one that is met scores a point; the letter with the highest
proportion wins, and a tie goes to whichever was described in more detail. Nothing is trained, so
nothing needs a dataset — but equally, nothing is learnt from your hands, so a description that is
wrong stays wrong until somebody fixes the file.

### One-handed (`"hands": 1`)

| key | values |
| --- | --- |
| `index` `middle` `ring` `pinky` | `up`, `half`, `curled` |
| `thumb` | `up`, `out`, `across`, `tucked` |
| `thumb_place` | `beyond`, `behind` — is the thumb past the folded fingers, or under them? |
| `nearest` | which finger the thumb has gone to: `index`, `middle`, `ring`, `pinky` |
| `touching` / `apart` | pairs like `["thumb-index"]` |
| `crossed` | `true` / `false` — has the index gone over the middle? |
| `spread` | `wide`, `together` — measured over the fingers that are OUT |
| `point` | `up`, `down`, `side` |
| `motion` | `hook` (a J) or `zigzag` (a Z) — a letter drawn rather than held |

### Two-handed (`"hands": 2`)

Prefix a condition with `a.` for the hand doing the spelling and `b.` for the flat one — the spelling
hand is worked out as the one showing the fewest fingers, so left-handers are not a special case. Plus:

| key | values |
| --- | --- |
| `contact` | which finger of the flat hand is being touched: `thumb`, `index`, `middle`, `ring`, `pinky`, or `""` for not touching |

## If you are adding one

Describe what you can defend and say plainly in `note` what you have left out. `bsl.json` covers the
five vowels and two consonants and says so; the rest of BSL turns on how the hands cross, brush and
move against each other, which these features cannot see. **Indian Sign Language is not here for the
same reason** — it is two-handed and the machinery is ready for it, but the alphabet should be written
or checked by somebody who signs it. A confident wrong answer is worse than no answer, and worst of
all for the person relying on it.

Check your file without a camera:

```bash
python3 -c "import sys; sys.path.insert(0,'.'); from core.signs import Alphabet; \
a=Alphabet.load('bsl'); print(a.name, a.hands, len(a.letters))"
```
