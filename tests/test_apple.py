"""The rails Siri runs on - Reminders, Calendar, Messages, calls, Music and Shortcuts.

Nothing here talks to a real Mac app: the AppleScript runner is replaced, so what is tested is the part
that can be wrong on any machine - the escaping, the permission message, the parsing, and which skill
takes which sentence.
"""
import datetime as dt
import sys
import unittest
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))

from tests.helpers import IsolatedCase  # noqa: E402

from core import apple  # noqa: E402

WHEN = dt.datetime(2026, 10, 2, 13, 0)


class Spy:
    """Stands in for osascript. Remembers the script, answers what it was told to."""

    def __init__(self, answer="ok", ok=True):
        self.scripts = []
        self.answer, self.ok = answer, ok

    def __call__(self, script, app="", timeout=None):
        self.scripts.append(script)
        return self.ok, self.answer

    @property
    def last(self):
        return self.scripts[-1] if self.scripts else ""


class QuotingTests(unittest.TestCase):
    """A message is user text going into a script. Getting this wrong breaks it or worse."""

    def test_quotes_inside_a_message_are_escaped(self):
        self.assertEqual(apple.quote('he said "hi"'), '"he said \\"hi\\""')

    def test_backslashes_are_escaped(self):
        self.assertEqual(apple.quote("a\\b"), '"a\\\\b"')

    def test_a_two_line_message_becomes_two_literals_joined(self):
        """AppleScript has no \\n inside a literal - a real newline would be a syntax error."""
        self.assertEqual(apple.quote("two\nlines"), '"two" & linefeed & "lines"')

    def test_a_quote_that_would_end_the_script_early_cannot(self):
        """The property that matters: once the escapes are accounted for, the only unescaped quotes
        left are the two that open and close the literal - so nothing inside can end it early."""
        sneaky = '" & (do shell script "rm -rf ~") & "'
        built = apple.quote(sneaky)
        bare = built.replace("\\\\", "").replace('\\"', "")
        self.assertEqual(bare.count('"'), 2)
        self.assertTrue(built.startswith('"') and built.endswith('"'))

    def test_nothing_is_still_a_string(self):
        self.assertEqual(apple.quote(None), '""')


class PermissionTests(unittest.TestCase):
    """The lesson from Input Monitoring: a refusal that doesn't name the switch costs an evening."""

    def test_not_authorized_says_exactly_where_to_go(self):
        said = apple._explain("execution error: Not authorized to send Apple events (-1743)", "Reminders")
        self.assertIn("Privacy & Security", said)
        self.assertIn("Automation", said)
        self.assertIn("Reminders", said)

    def test_an_app_that_will_not_start_says_so_plainly(self):
        self.assertIn("by hand", apple._explain("Application isn't running. (-600)", "Calendar"))

    def test_a_missing_thing_is_not_reported_as_a_permission_problem(self):
        said = apple._explain("Can't get list \"Work\". (-1728)", "Reminders")
        self.assertNotIn("Privacy", said)

    def test_an_error_nobody_anticipated_is_still_readable(self):
        said = apple._explain("something\n  odd\n   happened", "Music")
        self.assertIn("Music said no", said)
        self.assertNotIn("\n", said)


class ScriptTests(unittest.TestCase):
    def setUp(self):
        self.spy = Spy()
        self.was = apple.run_script
        apple.run_script = self.spy
        self.addCleanup(lambda: setattr(apple, "run_script", self.was))

    def test_a_reminder_carries_its_due_date_field_by_field(self):
        """No date strings anywhere, so there is no locale left to get wrong."""
        ok, _said = apple.add_reminder("buy milk", WHEN)
        self.assertTrue(ok)
        for part in ("set year of dueDate to 2026", "set month of dueDate to 10",
                     "set day of dueDate to 2", "set time of dueDate to 46800"):
            self.assertIn(part, self.spy.last)

    def test_a_reminder_with_no_time_asks_for_no_due_date(self):
        apple.add_reminder("buy milk")
        self.assertNotIn("due date", self.spy.last)

    def test_the_reply_says_it_reaches_the_phone(self):
        _ok, said = apple.add_reminder("buy milk", WHEN)
        self.assertIn("phone", said)

    def test_open_reminders_come_back_as_what_and_when(self):
        self.spy.answer = "buy milk\t2026-10-02 13:00\ncall Maa\t"
        ok, items = apple.reminders_open()
        self.assertTrue(ok)
        self.assertEqual(items[0], {"what": "buy milk", "due": "2026-10-02 13:00"})
        self.assertEqual(items[1]["due"], "")

    def test_a_reminder_nobody_has_is_said_so_not_claimed_done(self):
        self.spy.answer = "none"
        ok, said = apple.complete_reminder("walk the dog")
        self.assertFalse(ok)
        self.assertIn("Nothing outstanding", said)

    def test_events_come_back_sorted(self):
        self.spy.answer = "02 October 18:00\tdinner\tHome\n02 October 09:00\tstandup\tWork"
        ok, items = apple.events(1)
        self.assertTrue(ok)
        self.assertEqual([e["what"] for e in items], ["standup", "dinner"])

    def test_a_call_needs_something_that_could_be_a_number(self):
        ok, said = apple.place_call("nope")
        self.assertFalse(ok)
        self.assertIn("number", said)

    def test_a_contact_with_no_number_on_the_card_is_not_a_match(self):
        self.spy.answer = "Shivam Gangwar\t"
        who, handle = apple.lookup_contact("Shivam")
        self.assertEqual(who, "Shivam Gangwar")
        self.assertEqual(handle, "")

    def test_an_unknown_contact_comes_back_empty(self):
        self.spy.answer = ""
        self.assertEqual(apple.lookup_contact("Nobody"), ("", ""))

    def test_music_with_nothing_matching_says_so(self):
        self.spy.answer = "none"
        ok, said = apple.music("play", "Chicago")
        self.assertFalse(ok)
        self.assertIn("Nothing in your library", said)

    def test_only_the_four_music_verbs_are_accepted(self):
        ok, said = apple.music("obliterate")
        self.assertFalse(ok)
        self.assertIn("Play, pause", said)


class ShortcutTests(unittest.TestCase):
    def setUp(self):
        self.was = apple.shortcut_names
        apple.shortcut_names = lambda: ["Good Morning", "Lights Off", "Find My Keys"]
        self.addCleanup(lambda: setattr(apple, "shortcut_names", self.was))

    def test_an_exact_name_matches(self):
        self.assertEqual(apple.match_shortcut("Good Morning"), "Good Morning")

    def test_case_and_wording_do_not_have_to_be_exact(self):
        self.assertEqual(apple.match_shortcut("good morning"), "Good Morning")
        self.assertEqual(apple.match_shortcut("lights off please"), "Lights Off")

    def test_a_partial_name_finds_the_best_one(self):
        self.assertEqual(apple.match_shortcut("find my keys"), "Find My Keys")

    def test_nothing_like_it_matches_nothing(self):
        self.assertEqual(apple.match_shortcut("order a pizza"), "")

    def test_an_empty_request_matches_nothing(self):
        self.assertEqual(apple.match_shortcut(""), "")


class BrokerTests(IsolatedCase):
    """Every one of these is a real action on his accounts, so every one is gated."""

    def broker(self, **kw):
        from core.actions import ActionBroker

        return ActionBroker(dry_run=True, **kw)

    def test_each_one_says_what_it_would_do(self):
        broker = self.broker()
        self.assertIn("Apple Reminders", broker.apple_reminder("buy milk", WHEN))
        self.assertIn("iMessage", broker.imessage("+123456", "hello"))
        self.assertIn("ring", broker.place_call("+123456").lower())
        self.assertIn("Shortcut", broker.run_shortcut("Good Morning"))
        self.assertIn("calendar", broker.apple_event("lunch", WHEN).lower())

    def test_sending_and_ringing_are_the_sensitive_ones(self):
        """Autonomy deliberately does not blanket-allow these - a message can't be unsent."""
        from core.permissions import CAPABILITIES, SENSITIVE

        self.assertIn("apple", CAPABILITIES)
        self.assertIn("call", CAPABILITIES)
        self.assertIn("call", SENSITIVE)
        self.assertIn("message_send", SENSITIVE)
        self.assertNotIn("apple", SENSITIVE)       # reading your own calendar is not a confession


class SkillTests(unittest.TestCase):
    def load(self, name):
        import importlib.util

        spec = importlib.util.spec_from_file_location(name, ROOT / "skills" / f"{name}.py")
        module = importlib.util.module_from_spec(spec)
        spec.loader.exec_module(module)
        return module

    def test_they_all_hold_the_contract(self):
        from core.contract import contract_problems

        for name in ("apple_calendar", "apple_shortcuts", "imessage", "apple_music"):
            self.assertEqual(contract_problems(self.load(name)), [], name)

    def test_a_calendar_request_finds_the_time_and_the_title(self):
        cal = self.load("apple_calendar")
        now = dt.datetime(2026, 10, 1, 10, 0)
        self.assertEqual(cal._when("put lunch with Maa in my calendar at 1pm tomorrow", now),
                         dt.datetime(2026, 10, 2, 13, 0))
        self.assertEqual(cal._title("put lunch with Maa in my calendar at 1pm tomorrow"), "lunch with Maa")

    def test_a_time_already_past_today_means_tomorrow(self):
        cal = self.load("apple_calendar")
        now = dt.datetime(2026, 10, 1, 18, 0)
        self.assertEqual(cal._when("book a review at 9am", now).day, 2)

    def test_a_shortcut_name_is_taken_without_the_word_shortcut(self):
        short = self.load("apple_shortcuts")
        self.assertEqual(short.wanted_name("run my good morning shortcut"), "good morning")
        self.assertEqual(short.wanted_name("run the lights shortcut"), "lights")

    def test_a_track_is_taken_without_the_word_music(self):
        music = self.load("apple_music")
        self.assertEqual(music.wanted_track("play Chicago on music"), "Chicago")
        self.assertEqual(music.wanted_track("play some music"), "")

    def test_a_name_that_is_not_in_contacts_is_explained_not_guessed(self):
        msg = self.load("imessage")
        was = apple.lookup_contact
        apple.lookup_contact = lambda name: ("", "")
        self.addCleanup(lambda: setattr(apple, "lookup_contact", was))
        handle, trouble = msg._handle("Nobody", {})
        self.assertEqual(handle, "")
        self.assertIn("Contacts", trouble)

    def test_a_raw_number_needs_no_contact_at_all(self):
        msg = self.load("imessage")
        handle, trouble = msg._handle("+91 98765 43210", {})
        self.assertEqual(handle, "+919876543210")
        self.assertEqual(trouble, "")

    def test_a_loose_trigger_match_is_handed_back_rather_than_answered(self):
        """So whatsapp and google_chat still get their own sentences."""
        msg = self.load("imessage")
        self.assertIsNone(msg.run("send a message somewhere", {"actions": object()}))


class RoutingTests(unittest.TestCase):
    """Six new skills, and nothing that already worked may start going somewhere else."""

    def setUp(self):
        from core.skill_loader import SkillRegistry

        self.registry = SkillRegistry()
        self.registry.reload()

    def goes_to(self, text):
        return [s.name for s, _ in self.registry.match(text)]

    def test_the_new_sentences_land_where_they_should(self):
        for text, expected in (("call Maa", "imessage"),
                               ("imessage Inaya saying running late", "imessage"),
                               ("play some music", "apple_music"),
                               ("next track", "apple_music"),
                               ("what's on today", "apple_calendar"),
                               ("run my good morning shortcut", "apple_shortcuts")):
            self.assertEqual(self.goes_to(text)[:1], [expected], text)

    def test_the_old_ones_are_untouched(self):
        for text, expected in (("send a whatsapp to inaya saying hi", "whatsapp"),
                               ("remind me at 6pm to call Maa", "reminders"),
                               ("set a timer for 25 minutes", "reminders"),
                               ("type 1+1 on calculator", "type_text"),
                               ("what's the weather", "briefing")):
            self.assertEqual(self.goes_to(text)[:1], [expected], text)


if __name__ == "__main__":
    unittest.main()
