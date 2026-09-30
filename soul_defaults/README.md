# The soul, as it ships

These are the files JARVIS starts life with. They are *defaults*, not the live copies: on first run each
one is copied into `<user data>/soul/` (`~/Library/Application Support/JARVIS/soul` on this Mac) and it is
that copy JARVIS reads, and rewrites.

The live copies are deliberately not in this repository. This repository is public, and `USER.md` and
`MEMORY.md` are about a person.

Editing a file here changes what a *fresh* install wakes up as. To change this install, edit the live copy
(`jarvis soul edit <name>`) or just tell JARVIS - it can write these itself.

| File | What it holds | Who writes it |
|------|---------------|---------------|
| `SOUL.md` | Manner, values, what it will and won't do | JARVIS, when it learns something about how to be |
| `IDENTITY.md` | Name, what it calls you, how it sounds | you, or JARVIS during `jarvis soul bootstrap` |
| `USER.md` | Who you are and how you like things done | JARVIS, as it learns them |
| `MEMORY.md` | Durable facts worth keeping | the heartbeat, every half hour |
| `HABITS.md` | Operating rules - plan first, confirm before irreversible things | rarely; these are the rails |
| `BOOTSTRAP.md` | The introduction, on a fresh install only | JARVIS deletes it when you are both done |

`BOOTSTRAP.md` is seeded only when the soul folder is genuinely empty, so an install that already knows
who it is is never asked again. While it is there it goes first in the prompt, and
`jarvis soul bootstrap done` removes it.

`HABITS.md` is Ada-SI's `AGENTS.md` under a different name, so it can't be mistaken for the root
`AGENTS.md` convention that coding agents read.

Every write is recorded in `soul/changes.jsonl` with the text that was there before, so
`jarvis soul history` shows what it has made of itself and `jarvis soul revert <name>` undoes the last one.
