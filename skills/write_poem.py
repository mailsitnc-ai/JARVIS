# Evolved by JARVIS on 2026-09-28 17:34 for: write a short poem about an arc reactor
import random
import re

SKILL = {'name': 'write_poem', 'description': 'Generate a short poem on a given topic.', 'triggers': ['\\bwrite\\b[^.]{0,20}\\bpoem\\b'], 'version': 1, 'origin': 'evolved'}


def _extract_topic(request: str) -> str:
    # Look for "about <topic>" or "on <topic>"
    m = re.search(r"\b(?:about|on)\s+(.+)", request, re.IGNORECASE)
    if m:
        return m.group(1).strip(" .!?")
    # Fallback: take everything after the word "poem"
    parts = re.split(r"\bpoem\b", request, flags=re.IGNORECASE)
    if len(parts) > 1:
        return parts[1].strip(" .!?")
    return ""


def _simple_poem(topic: str) -> str:
    # Very small word bank for rhyme-like effect
    adjectives = ["bright", "silent", "glowing", "hidden", "endless", "swift"]
    verbs = ["shines", "whispers", "pulses", "dreams", "glitters", "sings"]
    nouns = ["light", "heart", "storm", "sky", "fire", "wave"]
    lines = []
    for _ in range(4):
        line = f"The {random.choice(adjectives)} {topic} {random.choice(verbs)} like a {random.choice(nouns)}."
        lines.append(line)
    return "\n".join(lines)


def run(request: str, context: dict) -> str:
    topic = _extract_topic(request)
    if not topic:
        return "Please tell me the topic you want a poem about."
    poem = _simple_poem(topic)
    return f"Here is a short poem about {topic}:\n\n{poem}"
