"""A skill with a page of its own - and, mostly, what that page is not allowed to do.

A page written by a language model is not trusted code. It runs on the same local server that JARVIS
itself listens on, where /ask will run any command on this Mac, so the isolation is the feature here.
"""
import json
import sys
import unittest
import urllib.error
import urllib.request
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))

from tests.helpers import IsolatedCase  # noqa: E402

from core import skillpages, skillstore, webui  # noqa: E402

SECRET = "test-secret"
DEMO = "<!doctype html><html><head><title>Tally</title></head><body>counting</body></html>"


def fetch(url, data=None):
    request = urllib.request.Request(
        url, data=json.dumps(data).encode() if data is not None else None,
        headers={"Content-Type": "application/json"} if data is not None else {})
    try:
        with urllib.request.urlopen(request, timeout=10) as answer:
            return answer.status, answer.read()
    except urllib.error.HTTPError as exc:
        return exc.code, exc.read()


class TokenTests(unittest.TestCase):
    def test_a_pages_token_is_only_good_for_its_own_skill(self):
        good = skillpages.token(SECRET, "tally")
        self.assertTrue(skillpages.allowed(SECRET, "tally", good))
        self.assertFalse(skillpages.allowed(SECRET, "other_skill", good))

    def test_a_token_is_not_the_desk_secret(self):
        """If it were, a page could read it out of its own URL and start issuing commands."""
        self.assertNotIn(SECRET, skillpages.token(SECRET, "tally"))

    def test_a_different_secret_gives_a_different_token(self):
        self.assertNotEqual(skillpages.token("one", "tally"), skillpages.token("two", "tally"))

    def test_nothing_and_nonsense_are_refused(self):
        for offered in ("", "nope", None):
            self.assertFalse(skillpages.allowed(SECRET, "tally", offered))

    def test_a_name_that_is_not_a_skill_name_is_refused(self):
        self.assertFalse(skillpages.allowed(SECRET, "../../etc/passwd", "anything"))
        with self.assertRaises(ValueError):
            skillpages.path_for("../../etc/passwd")


class FileTests(unittest.TestCase):
    def setUp(self):
        self.name = "test_page_skill"
        self.addCleanup(lambda: skillpages.path_for(self.name).unlink(missing_ok=True))

    def test_a_page_can_be_saved_and_read_back(self):
        skillpages.write(self.name, DEMO)
        self.assertTrue(skillpages.exists(self.name))
        self.assertIn("counting", skillpages.read(self.name))
        self.assertIn(self.name, skillpages.listed())

    def test_the_bridge_is_added_on_the_way_out_not_stored(self):
        """So a page written today keeps working when the bridge changes."""
        skillpages.write(self.name, DEMO)
        self.assertNotIn("window.jarvis", skillpages.path_for(self.name).read_text())
        self.assertIn("window.jarvis", skillpages.read(self.name))

    def test_a_page_with_no_head_still_gets_the_bridge(self):
        skillpages.write(self.name, "<p>bare</p>")
        served = skillpages.read(self.name)
        self.assertIn("window.jarvis", served)
        self.assertLess(served.index("window.jarvis"), served.index("bare"))

    def test_a_skill_with_no_page_reads_as_nothing(self):
        self.assertEqual(skillpages.read("no_such_skill_at_all"), "")

    def test_an_enormous_page_is_refused(self):
        with self.assertRaises(ValueError):
            skillpages.write(self.name, "x" * (skillpages.CAP + 1))


class ServedTests(IsolatedCase):
    def setUp(self):
        super().setUp()
        self.name = "test_page_skill"
        skillpages.write(self.name, DEMO)
        self.addCleanup(lambda: skillpages.path_for(self.name).unlink(missing_ok=True))
        self.desk = webui.Desk(lambda text: f"you said {text}")
        self.server = webui.Server(self.desk, port=0, secret=SECRET)
        self.server.start()
        self.addCleanup(self.server.stop)
        self.base = f"http://127.0.0.1:{self.server.port}"
        self.token = skillpages.token(SECRET, self.name)

    def page(self, tail="", token=None):
        got = self.token if token is None else token
        return f"{self.base}/skill/{self.name}{tail}?t={got}"

    def test_the_page_is_served_with_its_bridge(self):
        status, body = fetch(self.page())
        self.assertEqual(status, 200)
        self.assertIn(b"counting", body)
        self.assertIn(b"window.jarvis", body)

    def test_the_page_is_never_handed_the_desk_secret(self):
        """The whole point: with it, a forged page could POST to /ask and run anything."""
        _status, body = fetch(self.page())
        self.assertNotIn(SECRET.encode(), body)

    def test_without_the_token_there_is_no_page(self):
        self.assertEqual(fetch(f"{self.base}/skill/{self.name}")[0], 403)
        self.assertEqual(fetch(self.page(token="wrong"))[0], 403)

    def test_the_desk_secret_does_not_open_a_skill_page_either(self):
        """One key, one door - and the desk's key is not this door's."""
        self.assertEqual(fetch(f"{self.base}/skill/{self.name}?t={SECRET}")[0], 403)

    def test_a_page_can_read_and_write_its_own_store(self):
        self.assertEqual(json.loads(fetch(self.page("/data"))[1]), {})
        status, body = fetch(self.page("/data"), {"cups": 3})
        self.assertEqual(status, 200)
        self.assertEqual(json.loads(body)["cups"], 3)
        self.assertEqual(json.loads(fetch(self.page("/data"))[1]), {"cups": 3})
        self.assertEqual(skillstore.for_skill(self.name).get("cups"), 3)

    def test_writing_merges_rather_than_replaces(self):
        fetch(self.page("/data"), {"cups": 3})
        fetch(self.page("/data"), {"day": "monday"})
        self.assertEqual(json.loads(fetch(self.page("/data"))[1]), {"cups": 3, "day": "monday"})

    def test_a_page_can_empty_its_own_store(self):
        fetch(self.page("/data"), {"cups": 3})
        fetch(self.page("/data"), {"__clear": True})
        self.assertEqual(json.loads(fetch(self.page("/data"))[1]), {})

    def test_a_page_cannot_reach_another_skills_store(self):
        skillstore.for_skill("calculator").set("secret_number", 7)
        status, _body = fetch(f"{self.base}/skill/calculator/data?t={self.token}")
        self.assertEqual(status, 403)

    def test_a_page_cannot_ask_jarvis_to_do_anything(self):
        """It has the token for its own store and nothing else - /ask needs the secret it never saw."""
        self.assertEqual(fetch(f"{self.base}/ask?t={self.token}", {"text": "delete everything"})[0], 403)
        self.assertEqual(fetch(f"{self.base}/state?t={self.token}")[0], 403)

    def test_a_page_cannot_be_used_to_reach_up_out_of_the_pages_folder(self):
        for bad in ("..%2f..%2fcore%2fkeystore", "../../core/webui"):
            self.assertIn(fetch(f"{self.base}/skill/{bad}?t={self.token}")[0], (403, 404))

    def test_the_desk_itself_still_works(self):
        """The new routes must not have taken the old ones with them."""
        self.assertEqual(fetch(f"{self.base}/?k={SECRET}")[0], 200)
        self.assertEqual(fetch(f"{self.base}/state?k={SECRET}")[0], 200)
        self.assertEqual(fetch(f"{self.base}/ask?k={SECRET}", {"text": "hello"})[0], 200)

    def test_one_enormous_write_is_cut_off_before_it_is_even_read(self):
        """The server reads at most 64 KB of a request, so a single huge POST never reaches the store."""
        status, body = fetch(self.page("/data"), {"junk": "x" * (skillstore.CAP + 1)})
        self.assertEqual(status, 400)
        self.assertIn(b"isn't JSON", body)               # truncated mid-string, so it no longer parses
        self.assertEqual(json.loads(fetch(self.page("/data"))[1]), {})

    def test_filling_the_store_a_bit_at_a_time_is_refused_by_the_cap(self):
        """The 64 KB request limit stops one big write; the store's own cap stops a thousand small ones."""
        refused = None
        for i in range(12):
            status, body = fetch(self.page("/data"), {f"k{i}": "x" * 30_000})
            if status == 400:
                refused = body
                break
        self.assertIsNotNone(refused, "the store let itself be filled without complaint")
        self.assertIn(b"KB", refused)


if __name__ == "__main__":
    unittest.main()
