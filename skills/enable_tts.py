# Evolved by JARVIS on 2026-10-01 06:44 for: give youself a voice
SKILL = {'name': 'enable_tts', 'description': "Activate JARVIS's text‑to‑speech output for future responses.", 'triggers': ['\\byouself\\b'], 'version': 1, 'origin': 'evolved'}


def run(request: str, context: dict) -> str:
    # Any request that mentions giving JARVIS a voice should enable TTS.
    # Store the setting so other skills can check it later.
    context["store"].set("tts_enabled", True)
    return "Text‑to‑speech is now enabled. I will speak my responses."
