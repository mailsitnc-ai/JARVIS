# Evolved by JARVIS on 2026-09-26 13:51 for: open spotify and play Chicago by Michael Jackson
import re
import shlex

SKILL = {'name': 'open_and_play_media', 'description': 'Open Spotify and play a requested track or playlist.', 'triggers': ['\\bopen\\b[^.]{0,20}\\bspotify\\b'], 'version': 1, 'origin': 'evolved'}


def _extract_query(request: str) -> str:
    """
    Pull the part of the request that likely contains the track/playlist name.
    Looks for phrases after the word 'play' or after 'spotify' if no explicit 'play'.
    """
    # Try to find "play <something>"
    m = re.search(r"\bplay\s+(.+)", request, re.IGNORECASE)
    if m:
        return m.group(1).strip(' .!?')
    # Fallback: everything after the word 'spotify'
    m = re.search(r"\bspotify\b\s*(.*)", request, re.IGNORECASE)
    if m:
        return m.group(1).strip(' .!?')
    return ""


def run(request, context):
    # Ensure we have a query to play
    query = _extract_query(request)
    if not query:
        return "What would you like Spotify to play?"

    # Open Spotify (macOS app name is usually 'Spotify')
    open_result = context["actions"].open_app("Spotify")
    # open_app may return a message or None; we ignore it for flow

    # Build AppleScript to tell Spotify to play the query.
    # Spotify AppleScript supports: play track "track name" or play playlist "playlist name"
    # We'll use a generic play command with the query as a URI search.
    # Escape double quotes in the query for AppleScript.
    safe_query = query.replace('"', r'\"')
    applescript = f'''
        tell application "Spotify"
            activate
            try
                play track "{safe_query}"
            on error
                try
                    play playlist "{safe_query}"
                on error
                    play track "{safe_query}"
                end try
            end try
        end tell
    '''

    # Run the AppleScript via osascript using the broker's run_command.
    # The command list must be JSON‑serializable, so we split the script into a single argument.
    cmd = ["osascript", "-e", applescript]
    try:
        result = context["actions"].run_command(cmd)
    except Exception as e:
        # Propagate unexpected errors; JARVIS will surface them.
        raise

    # Provide a friendly response.
    return f"Asked Spotify to play “{query}”."
