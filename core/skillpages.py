"""A skill may come with a page of its own - so a forged skill can be a small app, not just a sentence.

A skill that returns text can tell you your water intake. A skill with a page can show you the week, let
you tap a button, and still be there tomorrow - because `context["store"]` (core/skillstore.py) is behind
it. Ada-SI's interactive skills work this way: a manifest, a template or custom HTML, and a JSON file per
skill that the UI reads and writes. JARVIS already has the JSON file and already runs a local web server
for its own interface, so what was missing was a door.

A page is `skills/pages/<skill_name>.html`. Nothing else: no manifest, no template list, no build step.
It is served by the desk server (core/webui.py) at /skill/<name>, and it gets one thing injected -

    jarvis.load()            -> the skill's store, as an object
    jarvis.save({...})       -> merge those keys into it
    jarvis.clear()           -> empty it

- which talks to that skill's own store and to nothing else.

That last part is the whole design, so it is worth being plain about why. The desk server is what JARVIS
itself listens on: /ask runs any command on this Mac. A page written by a language model is not trusted
code, and if it were served with the desk's secret in its URL it could read that secret out of
location.search and start issuing commands. So skill pages are exempt from the desk secret entirely and
carry a token derived from it per skill instead: the page can reach its own store, it cannot reach another
skill's, and it cannot reach /ask at all, because it has never been told the secret that route needs.
"""
from __future__ import annotations

import hashlib
import hmac
import re
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
PAGES = ROOT / "skills" / "pages"
CAP = 512 * 1024        # a page bigger than this is a mistake, not a page
_NAME = re.compile(r"[a-z0-9_]{1,60}")

# Injected above the page's own markup. Deliberately tiny and dependency-free: a forged page should not
# have to get fetch, JSON and error handling right to be useful.
BRIDGE = """<script>
window.jarvis = (function () {
  var where = location.pathname.replace(/\\/$/, "") + "/data" + location.search;
  function ask(method, body) {
    return fetch(where, {
      method: method,
      headers: {"content-type": "application/json"},
      body: body === undefined ? undefined : JSON.stringify(body)
    }).then(function (r) { return r.json(); }).catch(function () { return {}; });
  }
  return {
    load: function () { return ask("GET"); },
    save: function (fields) { return ask("POST", fields || {}); },
    clear: function () { return ask("POST", {__clear: true}); }
  };
})();
</script>
"""


def named(name: str) -> str:
    clean = str(name or "").strip().lower()
    if not _NAME.fullmatch(clean):
        raise ValueError(f"not a skill name: {name!r}")
    return clean


def path_for(name: str) -> Path:
    return PAGES / f"{named(name)}.html"


def exists(name: str) -> bool:
    try:
        return path_for(name).is_file()
    except ValueError:
        return False


def listed() -> list[str]:
    try:
        return sorted(p.stem for p in PAGES.glob("*.html") if _NAME.fullmatch(p.stem))
    except OSError:
        return []


def read(name: str) -> str:
    """The page, with the bridge put in. "" when there isn't one."""
    try:
        html = path_for(name).read_text(encoding="utf-8")
    except (OSError, ValueError):
        return ""
    if "</head>" in html:
        return html.replace("</head>", BRIDGE + "</head>", 1)
    return BRIDGE + html


def write(name: str, html: str) -> Path:
    """Save a page for a skill. The bridge is NOT stored - it is added on the way out, so a page written
    today keeps working when the bridge changes."""
    target = path_for(name)
    body = str(html or "")
    if len(body.encode("utf-8")) > CAP:
        raise ValueError(f"that page is bigger than {CAP // 1024} KB")
    PAGES.mkdir(parents=True, exist_ok=True)
    target.write_text(body, encoding="utf-8")
    return target


def token(secret: str, name: str) -> str:
    """A skill page's key: derived from the desk secret, but useless for anything except that skill.

    Derived rather than shared so that handing a page its key never hands it the secret that /ask needs.
    """
    return hmac.new(str(secret).encode("utf-8"), named(name).encode("utf-8"), hashlib.sha256).hexdigest()[:32]


def allowed(secret: str, name: str, offered: str) -> bool:
    try:
        return hmac.compare_digest(token(secret, name), str(offered or ""))
    except ValueError:
        return False


def url(name: str, port: int, secret: str) -> str:
    return f"http://127.0.0.1:{int(port)}/skill/{named(name)}?t={token(secret, name)}"
