# Evolved by JARVIS on 2026-10-01 19:13 for: hey jarvis give me ideas for a shot 5 minute film i could make
import random

# Trigger narrowed by hand: r"\bideas\b" claimed every message containing "ideas", so this skill
# answered unrelated brainstorms with film pitches. It now asks for a film in the same breath.
SKILL = {'name': 'hey_ideas', 'description': 'Give quick ideas for a short 5‑minute film.',
         'triggers': [r"\b(?:short\s+)?(?:film|movie)\b[^.\n]{0,40}\bideas?\b",
                      r"\bideas?\b[^.\n]{0,40}\b(?:film|movie|short\s+film)\b"],
         'version': 2, 'origin': 'evolved'}


def _pick_ideas():
    ideas = [
        "A silent conversation between two strangers on a park bench.",
        "A time‑loop where a coffee cup keeps refilling itself.",
        "A lost pet finds its way home using only street signs.",
        "A forgotten birthday card arrives years later, changing a life.",
        "A single photograph reveals a hidden secret when developed.",
        "A child discovers a tiny door in the backyard that leads nowhere.",
        "A street performer’s shadow starts acting on its own.",
        "A quick swap of identities at a costume shop leads to chaos.",
        "A rainstorm forces two people to share a tiny shelter and stories.",
        "A mysterious ringtone triggers a chain of unexpected events."
    ]
    return random.sample(ideas, 3)


def run(request, context):
    # No heavy parsing needed; just respond with a few fresh ideas.
    selected = _pick_ideas()
    response = "Here are a few quick 5‑minute film ideas:\n"
    for i, idea in enumerate(selected, 1):
        response += f"{i}. {idea}\n"
    return response.strip()
