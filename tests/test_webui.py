"""The new interface: what it serves, what it streams, and what it refuses."""
import json
import sys
import threading
import time
import unittest
import urllib.error
import urllib.request
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))

from core import webui  # noqa: E402


def get(url, data=None):
    request = urllib.request.Request(
        url, data=json.dumps(data).encode() if data is not None else None,
        headers={"Content-Type": "application/json"} if data is not None else {})
    try:
        with urllib.request.urlopen(request, timeout=10) as answer:
            return answer.status, answer.read()
    except urllib.error.HTTPError as exc:
        return exc.code, exc.read()


class DeskTests(unittest.TestCase):
    """The state behind the glass, with no HTTP involved."""

    def test_a_request_becomes_a_task_at_once(self):
        done = threading.Event()
        desk = webui.Desk(lambda text: done.wait(2) or "80 percent, sir.")
        task = desk.submit("what's my battery")
        self.assertEqual(task["state"], "running")
        self.assertEqual(task["text"], "what's my battery")
        done.set()

    def test_the_answer_lands_on_the_task_and_the_feed(self):
        desk = webui.Desk(lambda text: "It's 21:20.")
        watching = desk.feed.join()
        desk.submit("what time is it")
        kinds = []
        while "answer" not in kinds and len(kinds) < 12:
            kinds.append(json.loads(watching.get(timeout=3))["kind"])
        self.assertIn("answer", kinds)
        self.assertEqual(desk.state()["tasks"][0]["answer"], "It's 21:20.")

    def test_a_task_that_blows_up_is_shown_as_failed_not_lost(self):
        def explode(_text):
            raise RuntimeError("the skill fell over")

        desk = webui.Desk(explode)
        desk.submit("do the thing")
        time.sleep(0.4)
        task = desk.state()["tasks"][0]
        self.assertEqual(task["state"], "failed")
        self.assertIn("fell over", task["answer"])

    def test_the_picture_starts_with_the_work_and_stops_with_it(self):
        started, holding = [], threading.Event()
        desk = webui.Desk(lambda text: holding.wait(3) or "done")
        desk.feed.join()                              # a window is open and reading
        desk.live.touch = lambda: started.append("on")
        ending = []
        desk.live.settle = lambda seconds: ending.append("winding down")
        desk.submit("send a message")
        self.assertEqual(started, ["on"])
        holding.set()
        for _ in range(30):
            if ending:
                break
            time.sleep(0.05)
        self.assertEqual(ending, ["winding down"])

    def test_a_long_quiet_task_keeps_the_picture_up(self):
        """Five seconds of silence in the middle of a job is not the end of the job."""
        holding = threading.Event()
        desk = webui.Desk(lambda text: holding.wait(10) or "done")
        desk.feed.join()
        touched = []
        desk.live.touch = lambda: touched.append(1)
        desk.live.stop = lambda: None
        desk.submit("send a message on whatsapp")
        time.sleep(4.5)                          # no steps at all in that time
        self.assertGreaterEqual(len(touched), 3)  # once at the start, then kept alive
        holding.set()

    def test_hand_control_is_not_kept_alive(self):
        holding = threading.Event()
        desk = webui.Desk(lambda text: holding.wait(3) or "done")
        desk.feed.join()
        desk.live.stop = lambda: None
        desk.submit("activate hand control")
        desk.step("gesture", "Hand control on")
        touched = []
        desk.live.touch = lambda: touched.append(1)
        time.sleep(2.6)
        holding.set()
        self.assertEqual(touched, [])

    def test_no_picture_is_taken_when_no_window_is_open(self):
        """A picture of a screen nobody is looking at is waste, and worse than waste."""
        holding = threading.Event()
        desk = webui.Desk(lambda text: holding.wait(2) or "done")
        touched = []
        desk.live.touch = lambda: touched.append(1)
        desk.submit("send a message")
        desk.step("route", "Using skill 'message_send'")
        self.assertEqual(touched, [])
        holding.set()

    def test_the_picture_runs_on_after_the_task_says_it_is_done(self):
        """`open google` is finished before Chrome is on screen; cutting there shows you nothing."""
        holding = threading.Event()
        desk = webui.Desk(lambda text: holding.wait(3) or "done")
        desk.feed.join()
        desk.live.touch = lambda: None
        settled, stopped = [], []
        desk.live.settle = lambda seconds: settled.append(seconds)
        desk.live.stop = lambda: stopped.append(1)
        desk.submit("open google.com in chrome")
        holding.set()
        for _ in range(40):
            if settled:
                break
            time.sleep(0.05)
        self.assertEqual(settled, [webui.TAIL])
        self.assertEqual(stopped, [])          # not cut off - allowed to run down

    def test_hand_control_keeps_the_card_calm(self):
        """You are driving: nothing goes live and nothing is put in front of your screen."""
        holding = threading.Event()
        desk = webui.Desk(lambda text: holding.wait(2) or "done")
        desk.feed.join()
        touched, stopped = [], []
        desk.live.touch = lambda: touched.append(1)
        desk.live.stop = lambda: stopped.append(1)
        desk.submit("activate hand control")
        touched.clear()
        desk.step("gesture", "Hand control on - point to move")
        self.assertEqual(touched, [])             # never goes live
        self.assertTrue(stopped)                  # and puts down anything already showing
        self.assertTrue(desk.state()["tasks"][0]["quiet"])
        holding.set()

    def test_the_screen_is_told_the_moment_a_task_turns_quiet(self):
        """Four seconds of live picture over the screen you are pointing at is three too many."""
        holding = threading.Event()
        desk = webui.Desk(lambda text: holding.wait(2) or "done")
        desk.live.touch = lambda: None
        desk.live.stop = lambda: None
        desk.submit("activate hand control")
        watching = desk.feed.join()
        desk.step("gesture", "Hand control on")
        seen = [json.loads(watching.get(timeout=3)) for _ in range(2)]
        quiet = [m for m in seen if m["kind"] == "task"]
        self.assertTrue(quiet and quiet[0]["task"]["quiet"])
        holding.set()

    def test_an_ordinary_step_still_wakes_the_picture(self):
        holding = threading.Event()
        desk = webui.Desk(lambda text: holding.wait(2) or "done")
        desk.feed.join()
        desk.live.stop = lambda: None
        touched = []
        desk.live.touch = lambda: touched.append(1)
        desk.submit("open my notes")
        touched.clear()
        desk.step("route", "Using skill 'open_app'")
        self.assertEqual(touched, [1])
        self.assertFalse(desk.state()["tasks"][0]["quiet"])
        holding.set()

    def test_nothing_to_do_is_turned_down(self):
        self.assertIn("error", webui.Desk(lambda t: "x").submit("   "))

    def test_the_working_out_is_attached_to_what_is_running(self):
        """Steps are the proof: they must land on the task they belong to."""
        holding = threading.Event()
        desk = webui.Desk(lambda text: holding.wait(2) or "done")
        desk.submit("build me something")
        desk.step("route", "Using skill 'current_time'")
        self.assertEqual(desk.state()["tasks"][0]["steps"][0]["text"], "Using skill 'current_time'")
        holding.set()

    def test_a_watcher_that_stopped_reading_does_not_block_the_engine(self):
        desk = webui.Desk(lambda t: "ok")
        desk.feed.join()                      # joined and never read
        for _ in range(400):
            desk.feed.push("step", text="x")  # must not hang
        self.assertTrue(True)

    def test_the_five_lights_are_reported(self):
        names = [row["name"] for row in webui.Desk(lambda t: "x").systems()]
        # Evolution joined them: the loop that changes JARVIS had no light of its own, so the only
        # way to know whether it was allowed to act today was to ask it in a terminal.
        self.assertEqual(names, ["AI", "Voice", "Memory", "Cloud", "Evolution"])


class ServedTests(unittest.TestCase):
    def setUp(self):
        self.desk = webui.Desk(lambda text: f"you said {text}")
        self.server = webui.Server(self.desk, port=0, secret="test-secret")
        self.server.start()
        self.addCleanup(self.server.stop)
        self.base = f"http://127.0.0.1:{self.server.port}"

    def test_the_page_needs_the_secret(self):
        self.assertEqual(get(f"{self.base}/")[0], 403)
        status, body = get(f"{self.base}/?k=test-secret")
        self.assertEqual(status, 200)
        self.assertIn(b"Ask JARVIS", body)
        self.assertNotIn(b"__SECRET__", body)      # the page can talk back

    def test_it_listens_only_on_this_mac(self):
        self.assertEqual(self.server.httpd.server_address[0], "127.0.0.1")

    def test_state_comes_back_as_json(self):
        status, body = get(f"{self.base}/state?k=test-secret")
        self.assertEqual(status, 200)
        self.assertIn("systems", json.loads(body))

    def test_asking_starts_a_task(self):
        """The page is answered the moment the work starts - a quick skill may already be done."""
        status, body = get(f"{self.base}/ask?k=test-secret", data={"text": "hello"})
        self.assertEqual(status, 200)
        task = json.loads(body)
        self.assertEqual(task["text"], "hello")
        self.assertIn(task["state"], ("running", "done"))
        self.assertTrue(task["id"])

    def test_asking_without_the_secret_is_refused(self):
        self.assertEqual(get(f"{self.base}/ask", data={"text": "hello"})[0], 403)

    def test_the_styles_and_script_are_served(self):
        for path in ("/app.css", "/app.js"):
            status, body = get(f"{self.base}{path}?k=test-secret")
            self.assertEqual(status, 200, path)
            self.assertTrue(body)


if __name__ == "__main__":
    unittest.main()
