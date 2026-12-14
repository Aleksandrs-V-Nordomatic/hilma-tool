"""The portal step's two night-killers, without a browser, an account or the network.

The front page reloads itself after posting the browser's time zone, and a sign-on address
opened before that reload lands is cancelled by it: the browser helpers are driven here with a
fake page whose `wait_for_timeout` fires the events a real page would. An answer that is neither
an archive nor a page is asked again out of one per-run budget, says what it was in the
tender's private reason, and is counted by kind in the public log line.
"""
import io
import os
import shutil
import sys
import tempfile
import types
import unittest
import urllib.error
import zipfile
from unittest import mock

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))

import fi_cloudia
import net

URL = "https://tarjouspalvelu.fi/kaupunki?id=123456&tpk=00000000-0000-0000-0000-000000000000"
ROW = {"documents_host": "tarjouspalvelu.fi", "documents_url": URL,
       "documents_available": "external"}
USER = "buyer-facing@example.invalid"
PASSWORD = "not-a-password"
SECOND = " (on the second attempt)"
CALL = "https://tarjouspalvelu.fi" + "/Authentication/AsetaAikavyohykeSessioon"
SSO = "https://tarjouspalvelu.fi/Default/LoginSSO"


def archive(members):
    buf = io.BytesIO()
    with zipfile.ZipFile(buf, "w") as zf:
        for name, data in members:
            zf.writestr(name, data)
    return buf.getvalue()


def page(size, title=False):
    """An HTML page of exactly `size` bytes, carrying the portal's own title or not."""
    head = b"<!DOCTYPE html><html><head>" + (fi_cloudia.PORTAL_TITLE if title else b"") \
        + b"</head><body>"
    tail = b"</body></html>"
    data = head + b" " * (size - len(head) - len(tail)) + tail
    assert len(data) == size
    return data


PORTAL_PAGE = page(400, title=True)
BARE = page(243)
GOOD = archive([("a.pdf", b"%PDF-1")])

# The kind of answer sixteen tenders got on 2026-12-10: 46 bytes, neither an archive nor a page.
ODD = b"The operation could not be completed right now"
assert len(ODD) == 46
PLAIN = {"Content-Type": "text/plain"}


def odd_reason(text, size, content_type="text/plain"):
    if content_type:
        head = "%s (%d bytes, %s)" % (fi_cloudia.NOT_AN_ARCHIVE, size, content_type)
    else:
        head = "%s (%d bytes)" % (fi_cloudia.NOT_AN_ARCHIVE, size)
    return head if text is None else "%s: '%s'" % (head, text)


def declined_reason(size):
    return "the portal declined this tender's archive with a bare page (%d bytes)" % size


def answering(body, served_headers=None):
    """A `get` that serves the same answer every time."""
    def get(url, headers=None, timeout=None):
        return body, dict(served_headers or {})
    return get


def raising(exc):
    def get(url, headers=None, timeout=None):
        raise exc
    return get


class Answers(object):
    """A fake `get` serving answers in order: bytes, (bytes, headers), or an exception."""

    def __init__(self, *answers):
        self.answers = list(answers)
        self.cookies = []

    def __call__(self, url, headers=None, timeout=None):
        self.cookies.append((headers or {}).get("Cookie"))
        answer = self.answers.pop(0) if self.answers else b""
        if isinstance(answer, BaseException):
            raise answer
        if isinstance(answer, tuple):
            return answer[0], dict(answer[1])
        return answer, {}


# --- the browser helpers ------------------------------------------------------------------


class Clock(object):
    """`time.monotonic`, moved only by the fake page's waits."""

    def __init__(self):
        self.now = 1000.0

    def __call__(self):
        return self.now


class FakePage(object):
    """Stands in for a Playwright page. Events are fired from inside `wait_for_timeout`."""

    def __init__(self, clock=None, gotos=None, load_error=None):
        self.handlers = {}
        self.main_frame = types.SimpleNamespace(name="main")
        self.log = []
        self.waits = []
        self.events = {}
        self.clock = clock
        self.gotos = list(gotos or [])
        self.load_error = load_error

    def on(self, event, handler):
        self.handlers.setdefault(event, []).append(handler)

    def fire(self, event, arg):
        for handler in list(self.handlers.get(event, [])):
            handler(arg)

    def at(self, wait, event, arg):
        """Fire `event` during the `wait`-th call of wait_for_timeout (1-based)."""
        self.events.setdefault(wait, []).append((event, arg))

    def wait_for_timeout(self, ms):
        self.waits.append(ms)
        self.log.append(("timeout", ms))
        if len(self.waits) > 5000:
            raise AssertionError("the wait never ended")
        if self.clock is not None:
            self.clock.now += ms / 1000.0
        for event, arg in self.events.get(len(self.waits), ()):
            self.fire(event, arg)

    def wait_for_load_state(self, state="load", timeout=None):
        self.log.append(("load", state, timeout))
        if self.load_error is not None:
            raise self.load_error

    def goto(self, url, wait_until=None, timeout=None):
        self.log.append(("goto", url, wait_until, timeout))
        outcome = self.gotos.pop(0) if self.gotos else None
        if isinstance(outcome, BaseException):
            raise outcome
        return outcome

    def loads(self):
        return [entry for entry in self.log if entry[0] == "load"]


def answer(ok=True, url=CALL):
    return types.SimpleNamespace(url=url, ok=ok)


ABORTED = "Page.goto: net::ERR_ABORTED at %s" % SSO
INTERRUPTED = ('Page.goto: Navigation to "%s" is interrupted by another navigation to '
               '"https://tarjouspalvelu.fi/"' % SSO)
TIMEOUT = "Page.goto: Timeout 60000ms exceeded."


class TheConstants(unittest.TestCase):
    def test_the_sign_in_constants(self):
        self.assertEqual(fi_cloudia.TIME_ZONE_CALL, "/Authentication/AsetaAikavyohykeSessioon")
        self.assertEqual(fi_cloudia.SETTLE_SECONDS, 20)
        self.assertEqual(fi_cloudia.NAV_TRIES, 3)
        self.assertEqual(set(fi_cloudia.CUT_SHORT),
                         {"ERR_ABORTED", "interrupted by another navigation"})
        self.assertEqual(len(fi_cloudia.CUT_SHORT), 2)

    def test_the_archive_constants(self):
        self.assertEqual(tuple(fi_cloudia.ARCHIVE_PAUSES), (30, 120))
        self.assertEqual(fi_cloudia.ARCHIVE_PATIENCE, 900)
        self.assertEqual(fi_cloudia.NOT_AN_ARCHIVE,
                         "the portal served something that is not an archive")
        self.assertEqual(fi_cloudia.SAID_BYTES, 512)

    def test_the_kinds_and_the_patience(self):
        self.assertEqual(set(fi_cloudia.KINDS),
                         {"sign-in", "not an archive", "declined", "signed out", "other"})
        self.assertEqual(set(fi_cloudia.PATIENCE), {"left", "asked again", "read on a later ask"})


class WatchingTheReload(unittest.TestCase):
    """`_watch_reload`: the time-zone call's answer, then a main-frame navigation after it."""

    def setUp(self):
        self.page = FakePage()
        self.seen = fi_cloudia._watch_reload(self.page)

    def test_nothing_seen_at_first_and_both_events_watched(self):
        self.assertEqual(self.seen, {"answered": False, "reloads": False, "reloaded": False})
        self.assertIn("response", self.page.handlers)
        self.assertIn("framenavigated", self.page.handlers)

    def test_a_successful_call_is_answered_and_starts_a_reload(self):
        self.page.fire("response", answer(ok=True))
        self.assertTrue(self.seen["answered"])
        self.assertTrue(self.seen["reloads"])
        self.assertFalse(self.seen["reloaded"])

    def test_a_failed_call_is_answered_and_starts_none(self):
        self.page.fire("response", answer(ok=False))
        self.assertTrue(self.seen["answered"])
        self.assertFalse(self.seen["reloads"])

    def test_a_call_with_a_query_is_still_the_call(self):
        self.page.fire("response", answer(url=CALL + "?offset=120"))
        self.assertTrue(self.seen["answered"])

    def test_any_other_response_is_ignored(self):
        self.page.fire("response", answer(url="https://tarjouspalvelu.fi/Scripts/site.js"))
        self.page.fire("response", answer(url="https://tarjouspalvelu.fi/", ok=True))
        self.assertEqual(self.seen, {"answered": False, "reloads": False, "reloaded": False})

    def test_the_main_frame_navigating_after_the_answer_is_the_reload(self):
        self.page.fire("response", answer())
        self.page.fire("framenavigated", self.page.main_frame)
        self.assertTrue(self.seen["reloaded"])

    def test_a_navigation_before_the_answer_is_not_the_reload(self):
        self.page.fire("framenavigated", self.page.main_frame)
        self.assertFalse(self.seen["reloaded"])
        self.page.fire("response", answer())
        self.assertTrue(self.seen["answered"])
        self.assertFalse(self.seen["reloaded"])

    def test_another_frame_navigating_is_not_the_reload(self):
        self.page.fire("response", answer())
        self.page.fire("framenavigated", types.SimpleNamespace(name="banner"))
        self.assertFalse(self.seen["reloaded"])


class Settling(unittest.TestCase):
    """`_settle`: at most the given seconds, ended early by the reload or by a failed call."""

    def setUp(self):
        self.clock = Clock()
        for target, value in (("time.monotonic", self.clock),
                              ("time.sleep", lambda s: None)):
            patcher = mock.patch(target, value)
            patcher.start()
            self.addCleanup(patcher.stop)
        self.page = FakePage(clock=self.clock)
        self.seen = fi_cloudia._watch_reload(self.page)

    def waited(self):
        return sum(self.page.waits) / 1000.0

    def test_a_page_that_makes_no_call_ends_the_wait_after_twenty_seconds(self):
        self.assertIsNone(fi_cloudia._settle(self.page, self.seen))
        self.assertGreaterEqual(self.waited(), fi_cloudia.SETTLE_SECONDS)
        self.assertLessEqual(self.waited(), fi_cloudia.SETTLE_SECONDS + 0.25)
        self.assertEqual(set(self.page.waits), {250})
        self.assertEqual(self.page.loads(), [])

    def test_the_seconds_can_be_given(self):
        self.assertIsNone(fi_cloudia._settle(self.page, self.seen, seconds=5))
        self.assertGreaterEqual(self.waited(), 5)
        self.assertLessEqual(self.waited(), 5.25)

    def test_the_reload_landing_ends_the_wait_and_its_page_is_loaded(self):
        self.page.at(2, "response", answer(ok=True))
        self.page.at(3, "framenavigated", self.page.main_frame)
        self.assertIsNone(fi_cloudia._settle(self.page, self.seen))
        self.assertTrue(self.seen["reloaded"])
        self.assertLess(self.waited(), 2)
        self.assertEqual(self.page.loads(), [("load", "domcontentloaded", 30000)])

    def test_a_failed_call_ends_the_wait_at_once(self):
        self.page.at(1, "response", answer(ok=False))
        self.assertIsNone(fi_cloudia._settle(self.page, self.seen))
        self.assertEqual(len(self.page.waits), 1)
        self.assertEqual(self.page.loads(), [])

    def test_a_call_that_already_failed_does_not_wait_out_the_seconds(self):
        self.page.fire("response", answer(ok=False))
        fi_cloudia._settle(self.page, self.seen)
        self.assertLessEqual(len(self.page.waits), 1)

    def test_a_successful_call_without_its_reload_waits_out_the_seconds_and_does_not_fail(self):
        self.page.at(1, "response", answer(ok=True))
        self.assertIsNone(fi_cloudia._settle(self.page, self.seen, seconds=5))
        self.assertGreaterEqual(self.waited(), 5)
        self.assertEqual(self.page.loads(), [])

    def test_a_navigation_without_the_call_does_not_end_the_wait(self):
        self.page.at(1, "framenavigated", self.page.main_frame)
        fi_cloudia._settle(self.page, self.seen, seconds=5)
        self.assertGreaterEqual(self.waited(), 5)
        self.assertEqual(self.page.loads(), [])

    def test_another_frame_after_the_call_does_not_end_the_wait(self):
        self.page.at(1, "response", answer(ok=True))
        self.page.at(2, "framenavigated", types.SimpleNamespace(name="banner"))
        fi_cloudia._settle(self.page, self.seen, seconds=5)
        self.assertGreaterEqual(self.waited(), 5)


class CutShort(unittest.TestCase):
    def test_the_two_messages_are_cut_short(self):
        self.assertTrue(fi_cloudia._cut_short(RuntimeError(ABORTED)))
        self.assertTrue(fi_cloudia._cut_short(RuntimeError(INTERRUPTED)))

    def test_any_other_message_is_not(self):
        self.assertFalse(fi_cloudia._cut_short(RuntimeError(TIMEOUT)))
        self.assertFalse(fi_cloudia._cut_short(
            RuntimeError("Page.goto: net::ERR_NAME_NOT_RESOLVED at %s" % SSO)))
        self.assertFalse(fi_cloudia._cut_short(RuntimeError()))


class OpeningAgain(unittest.TestCase):
    """`_open`: a navigation cut short is opened again, three times in all; nothing else is."""

    def setUp(self):
        patcher = mock.patch("time.sleep", lambda s: None)
        patcher.start()
        self.addCleanup(patcher.stop)

    def gotos(self, page):
        return [i for i, entry in enumerate(page.log) if entry[0] == "goto"]

    def test_an_address_that_opens_is_opened_once(self):
        page = FakePage()
        self.assertIsNone(fi_cloudia._open(page, SSO))
        self.assertEqual(page.log, [("goto", SSO, "domcontentloaded", 60000)])

    def test_cut_short_then_opened(self):
        page = FakePage(gotos=[RuntimeError(ABORTED), None])
        self.assertIsNone(fi_cloudia._open(page, SSO))
        at = self.gotos(page)
        self.assertEqual(len(at), 2)
        for i in at:
            self.assertEqual(page.log[i], ("goto", SSO, "domcontentloaded", 60000))
        between = page.log[at[0] + 1:at[1]]
        self.assertEqual(sorted(between, key=repr),
                         sorted([("load", "domcontentloaded", 30000), ("timeout", 1000)],
                                key=repr))

    def test_interrupted_by_another_navigation_is_also_opened_again(self):
        page = FakePage(gotos=[RuntimeError(INTERRUPTED), None])
        self.assertIsNone(fi_cloudia._open(page, SSO))
        self.assertEqual(len(self.gotos(page)), 2)

    def test_a_failing_wait_between_attempts_is_swallowed(self):
        page = FakePage(gotos=[RuntimeError(ABORTED), None],
                        load_error=RuntimeError("Timeout 30000ms exceeded."))
        self.assertIsNone(fi_cloudia._open(page, SSO))
        self.assertEqual(len(self.gotos(page)), 2)

    def test_three_times_in_all_then_the_last_error(self):
        errors = [RuntimeError(ABORTED), RuntimeError(INTERRUPTED), RuntimeError(ABORTED + " 3")]
        page = FakePage(gotos=errors + [None])
        with self.assertRaises(RuntimeError) as caught:
            fi_cloudia._open(page, SSO)
        self.assertIs(caught.exception, errors[-1])
        self.assertEqual(len(self.gotos(page)), fi_cloudia.NAV_TRIES)

    def test_any_other_error_is_raised_at_once(self):
        error = RuntimeError(TIMEOUT)
        page = FakePage(gotos=[error, None])
        with self.assertRaises(RuntimeError) as caught:
            fi_cloudia._open(page, SSO)
        self.assertIs(caught.exception, error)
        self.assertEqual(len(self.gotos(page)), 1)

    def test_another_error_after_a_cut_short_one_is_raised_at_once(self):
        error = RuntimeError(TIMEOUT)
        page = FakePage(gotos=[RuntimeError(ABORTED), error, None])
        with self.assertRaises(RuntimeError) as caught:
            fi_cloudia._open(page, SSO)
        self.assertIs(caught.exception, error)
        self.assertEqual(len(self.gotos(page)), 2)


# --- the run's state ----------------------------------------------------------------------


class Run(unittest.TestCase):
    """A fresh run: no session, nothing counted, the whole patience, no real pause."""

    def setUp(self):
        self.home = tempfile.mkdtemp(prefix="fi-cloudia-")
        self.addCleanup(shutil.rmtree, self.home, ignore_errors=True)
        self._session = dict(fi_cloudia._SESSION)
        self._counts = dict(fi_cloudia.COUNTS)
        self._kinds = dict(fi_cloudia.KINDS)
        self._patience = dict(fi_cloudia.PATIENCE)
        self._env = {k: os.environ.get(k) for k in ("CLOUDIA_USERNAME", "CLOUDIA_PASSWORD")}
        self._sign_in = fi_cloudia.sign_in
        self._pause = fi_cloudia.RETRY_PAUSE
        self.addCleanup(self.restore)
        fi_cloudia._SESSION.update(cookie=None, agent=None, failed=None, again_failed=None)
        for key in fi_cloudia.COUNTS:
            fi_cloudia.COUNTS[key] = 0
        for key in fi_cloudia.KINDS:
            fi_cloudia.KINDS[key] = 0
        fi_cloudia.PATIENCE.update({"left": fi_cloudia.ARCHIVE_PATIENCE, "asked again": 0,
                                    "read on a later ask": 0})
        self.slept = []
        patcher = mock.patch("time.sleep", side_effect=lambda s: self.slept.append(s))
        patcher.start()
        self.addCleanup(patcher.stop)

    def restore(self):
        fi_cloudia._SESSION.update(self._session)
        fi_cloudia._SESSION["again_failed"] = self._session.get("again_failed")
        fi_cloudia.COUNTS.update(self._counts)
        fi_cloudia.KINDS.clear()
        fi_cloudia.KINDS.update(self._kinds)
        fi_cloudia.PATIENCE.clear()
        fi_cloudia.PATIENCE.update(self._patience)
        fi_cloudia.sign_in = self._sign_in
        fi_cloudia.RETRY_PAUSE = self._pause
        for key, value in self._env.items():
            if value is None:
                os.environ.pop(key, None)
            else:
                os.environ[key] = value

    def account(self):
        os.environ["CLOUDIA_USERNAME"] = USER
        os.environ["CLOUDIA_PASSWORD"] = PASSWORD
        self.sign_ins = 0

        def sign_in(user, password):
            self.sign_ins += 1
            return "ASP.NET_SessionId=s%d" % self.sign_ins, "TestAgent"
        fi_cloudia.sign_in = sign_in

    def fetch(self, get):
        return fi_cloudia.fetch_into(self.home, ROW, get=get)


class SingleSignOn(Run):
    """Single sign-on that did not reach the Cloudia form is the portal's, not the account's."""

    def setUp(self):
        super().setUp()
        fi_cloudia.RETRY_PAUSE = 0
        os.environ["CLOUDIA_USERNAME"] = USER
        os.environ["CLOUDIA_PASSWORD"] = PASSWORD
        self.calls = []

    def answers(self, *outcomes):
        queue = list(outcomes)

        def sign_in(user, password):
            self.calls.append((user, password))
            outcome = queue.pop(0)
            if isinstance(outcome, BaseException):
                raise outcome
            return outcome
        fi_cloudia.sign_in = sign_in

    @staticmethod
    def sso():
        return fi_cloudia.SignInFailed("single sign-on did not reach the Cloudia form",
                                       transient=True)

    def test_it_gets_one_more_try(self):
        self.answers(self.sso(), ("ASP.NET_SessionId=s1", "TestAgent"))
        self.assertEqual(fi_cloudia.session(), ("ASP.NET_SessionId=s1", "TestAgent"))
        self.assertEqual(len(self.calls), 2)
        self.assertEqual(self.slept, [0])

    def test_twice_says_it_was_the_second_attempt(self):
        self.answers(self.sso(), self.sso(), ("never", "used"))
        with self.assertRaises(fi_cloudia.SignInFailed) as caught:
            fi_cloudia.session()
        self.assertEqual(str(caught.exception),
                         "single sign-on did not reach the Cloudia form" + SECOND)
        self.assertEqual(len(self.calls), 2)


# --- what such an answer was --------------------------------------------------------------


class WhatTheAnswerWas(unittest.TestCase):
    """`download`: the reason names the size, the content type and the answer's own text."""

    def said(self, body, headers=None):
        data, reason, signed_out = fi_cloudia.download("1", "c", "a",
                                                       get=answering(body, headers))
        self.assertIsNone(data)
        self.assertFalse(signed_out)
        return reason

    def test_the_measured_answer(self):
        self.assertEqual(self.said(ODD, PLAIN), odd_reason(ODD.decode(), 46))

    def test_the_content_type_in_any_letter_case(self):
        self.assertEqual(self.said(ODD, {"content-type": "text/plain"}),
                         odd_reason(ODD.decode(), 46))
        self.assertEqual(self.said(ODD, {"CONTENT-TYPE": "text/plain"}),
                         odd_reason(ODD.decode(), 46))

    def test_no_content_type_is_left_out(self):
        self.assertEqual(self.said(ODD), odd_reason(ODD.decode(), 46, content_type=None))

    def test_whitespace_folds_to_single_spaces(self):
        body = b"line  one\r\n\tline\n\ntwo"
        self.assertEqual(self.said(body, PLAIN), odd_reason("line one line two", len(body)))

    def test_unprintable_characters_are_dropped(self):
        body = b"no\x00 fi\x07le"
        self.assertEqual(self.said(body, PLAIN), odd_reason("no file", len(body)))

    def test_the_text_is_cut_at_160_characters(self):
        body = b"y" * 300
        self.assertEqual(self.said(body, PLAIN), odd_reason("y" * 160, 300))

    def test_an_answer_of_512_bytes_still_says_its_text(self):
        body = b"z" * fi_cloudia.SAID_BYTES
        self.assertEqual(self.said(body, PLAIN), odd_reason("z" * 160, 512))

    def test_a_longer_answer_leaves_its_text_out(self):
        body = b"z" * (fi_cloudia.SAID_BYTES + 1)
        self.assertEqual(self.said(body, PLAIN), odd_reason(None, 513))
        self.assertEqual(self.said(body), odd_reason(None, 513, content_type=None))

    def test_a_status_net_does_not_retry_is_named(self):
        for code in (403, 404):
            refusal = urllib.error.HTTPError(URL, code, "no", {}, None)
            data, reason, signed_out = fi_cloudia.download("1", "c", "a", get=raising(refusal))
            self.assertIsNone(data)
            self.assertFalse(signed_out)
            self.assertEqual(reason, "the portal answered HTTP %d" % code)


# --- asked again --------------------------------------------------------------------------


class AskedAgain(Run):
    """`fetch_into`: 30 seconds, then 120 more, out of 900 per run."""

    def setUp(self):
        super().setUp()
        self.account()

    def test_read_on_the_second_ask(self):
        get = Answers((ODD, PLAIN), GOOD)
        out = self.fetch(get)
        self.assertEqual(out["status"], "read")
        self.assertEqual(self.slept, [30])
        self.assertEqual(get.cookies, ["ASP.NET_SessionId=s1"] * 2)
        self.assertEqual(self.sign_ins, 1)
        self.assertEqual(fi_cloudia.PATIENCE,
                         {"left": 870, "asked again": 1, "read on a later ask": 1})
        self.assertEqual(sum(fi_cloudia.KINDS.values()), 0)

    def test_read_on_the_third_ask(self):
        get = Answers((ODD, PLAIN), (ODD, PLAIN), GOOD)
        out = self.fetch(get)
        self.assertEqual(out["status"], "read")
        self.assertEqual(self.slept, [30, 120])
        self.assertEqual(len(get.cookies), 3)
        self.assertEqual(fi_cloudia.PATIENCE,
                         {"left": 750, "asked again": 2, "read on a later ask": 1})

    def test_three_such_answers_fail_with_the_last(self):
        get = Answers((b"first odd answer", PLAIN), (b"second odd answer", PLAIN),
                      (b"third odd answer", PLAIN), GOOD)
        out = self.fetch(get)
        self.assertEqual(out["status"], "failed")
        self.assertEqual(out["reason"], odd_reason("third odd answer", 16))
        self.assertEqual(self.slept, [30, 120])
        self.assertEqual(len(get.cookies), 3)
        self.assertEqual(self.sign_ins, 1)
        self.assertEqual(fi_cloudia.KINDS["not an archive"], 1)
        self.assertEqual(fi_cloudia.PATIENCE["read on a later ask"], 0)

    def test_an_answer_of_another_kind_is_not_asked_again(self):
        get = Answers((ODD, PLAIN), BARE, GOOD)
        out = self.fetch(get)
        self.assertEqual(out["status"], "failed")
        self.assertEqual(out["reason"], declined_reason(243))
        self.assertEqual(self.slept, [30])
        self.assertEqual(len(get.cookies), 2)

    def test_the_reason_masks_the_account(self):
        body = ("denied for %s / %s" % (USER, PASSWORD)).encode()
        out = self.fetch(Answers((body, PLAIN), (body, PLAIN), (body, PLAIN)))
        self.assertEqual(out["reason"],
                         odd_reason("denied for <account> / <account>", len(body)))
        self.assertNotIn(USER, out["reason"])
        self.assertNotIn(PASSWORD, out["reason"])

    def test_a_pause_the_budget_cannot_cover_is_not_taken(self):
        fi_cloudia.PATIENCE["left"] = 100
        get = Answers((b"first odd answer", PLAIN), (b"second odd answer", PLAIN), GOOD)
        out = self.fetch(get)
        self.assertEqual(out["status"], "failed")
        self.assertEqual(out["reason"], odd_reason("second odd answer", 17))
        self.assertEqual(self.slept, [30])
        self.assertEqual(len(get.cookies), 2)
        self.assertEqual(fi_cloudia.PATIENCE["left"], 70)

    def test_a_budget_that_just_covers_a_pause_takes_it(self):
        fi_cloudia.PATIENCE["left"] = 30
        get = Answers((ODD, PLAIN), GOOD)
        self.assertEqual(self.fetch(get)["status"], "read")
        self.assertEqual(self.slept, [30])
        self.assertEqual(fi_cloudia.PATIENCE["left"], 0)

    def test_no_budget_no_pause(self):
        fi_cloudia.PATIENCE["left"] = 20
        get = Answers((ODD, PLAIN), GOOD)
        out = self.fetch(get)
        self.assertEqual(out["status"], "failed")
        self.assertEqual(out["reason"], odd_reason(ODD.decode(), 46))
        self.assertEqual(self.slept, [])
        self.assertEqual(len(get.cookies), 1)
        self.assertEqual(fi_cloudia.PATIENCE["asked again"], 0)

    def test_the_budget_is_one_for_the_whole_run(self):
        get = Answers(*([(ODD, PLAIN)] * 19))
        for _ in range(6):
            self.assertEqual(self.fetch(get)["status"], "failed")
        self.assertEqual(self.slept, [30, 120] * 6)
        self.assertEqual(fi_cloudia.PATIENCE["left"], 0)
        self.assertEqual(len(get.cookies), 18)
        self.assertEqual(self.fetch(get)["status"], "failed")
        self.assertEqual(len(get.cookies), 19)
        self.assertEqual(self.slept, [30, 120] * 6)
        self.assertEqual(fi_cloudia.KINDS["not an archive"], 7)


class NeverAskedAgain(Run):
    """An archive, a page, an empty body or a transport failure costs one request and no pause."""

    def setUp(self):
        super().setUp()
        self.account()

    def once(self, first):
        get = Answers(first, GOOD)
        out = self.fetch(get)
        self.assertEqual(self.slept, [])
        self.assertEqual(fi_cloudia.PATIENCE["asked again"], 0)
        self.assertEqual(len(get.cookies), 1)
        return out

    def test_an_archive(self):
        self.assertEqual(self.once(GOOD)["status"], "read")

    def test_an_archive_with_no_files(self):
        self.assertEqual(self.once(archive([]))["status"], "failed")

    def test_a_bare_page(self):
        self.assertEqual(self.once(BARE)["reason"], declined_reason(243))

    def test_an_empty_body(self):
        self.assertEqual(self.once((b"", PLAIN))["status"], "failed")

    def test_a_transport_failure(self):
        self.assertEqual(self.once(net.Unreachable("could not ask"))["status"], "failed")

    def test_a_refusal_by_status(self):
        out = self.once(urllib.error.HTTPError(URL, 403, "Forbidden", {}, None))
        self.assertEqual(out["status"], "failed")
        self.assertEqual(out["reason"], "the portal answered HTTP 403")


# --- counted by kind ----------------------------------------------------------------------


class ByKind(Run):
    def test_each_named_failure_is_counted_under_its_kind(self):
        self.account()
        get = Answers(BARE, (ODD, PLAIN), (ODD, PLAIN), (ODD, PLAIN),
                      PORTAL_PAGE, PORTAL_PAGE, GOOD)
        outs = [self.fetch(get)["status"] for _ in range(4)]
        self.assertEqual(outs, ["failed", "failed", "failed", "read"])
        self.assertEqual(fi_cloudia.KINDS, {"sign-in": 0, "not an archive": 1, "declined": 1,
                                            "signed out": 1, "other": 0})

    def test_a_failed_sign_in_counts_once_per_tender(self):
        os.environ["CLOUDIA_USERNAME"] = USER
        os.environ["CLOUDIA_PASSWORD"] = PASSWORD

        def refuse(user, password):
            raise fi_cloudia.SignInFailed("the portal refused the account")
        fi_cloudia.sign_in = refuse
        for _ in range(2):
            self.assertEqual(self.fetch(Answers(GOOD))["status"], "failed")
        self.assertEqual(fi_cloudia.KINDS["sign-in"], 2)
        self.assertEqual(sum(fi_cloudia.KINDS.values()), 2)

    def test_skipped_for_want_of_an_account_is_no_failure(self):
        os.environ.pop("CLOUDIA_USERNAME", None)
        self.assertEqual(self.fetch(Answers(GOOD))["status"], "skipped")
        self.assertEqual(sum(fi_cloudia.KINDS.values()), 0)


class TheLogLine(Run):
    """`summary`: counts only, failures by kind, and how asking again went."""

    HEAD = "tarjouspalvelu: %d read, %d failed, %d skipped for want of an account"
    ASKED = r"; asked again %d time(?:s|\(s\))?, %d read on a later ask"

    def failed_part(self, line):
        self.assertIn("; failed: ", line)
        return line.split("; failed: ", 1)[1].split("; asked again", 1)[0]

    def test_nothing_counted_is_no_line(self):
        self.assertIsNone(fi_cloudia.summary())

    def test_only_the_kinds_that_failed_are_named(self):
        self.account()
        get = Answers(BARE, BARE, (ODD, PLAIN), (ODD, PLAIN), (ODD, PLAIN), GOOD)
        for _ in range(4):
            self.fetch(get)
        line = fi_cloudia.summary()
        self.assertTrue(line.startswith(self.HEAD % (1, 3, 0) + "; failed: "), line)
        part = self.failed_part(line)
        self.assertIn("declined", part)
        self.assertIn("not an archive", part)
        self.assertIn("2", part)
        self.assertIn("1", part)
        for kind in ("sign-in", "signed out", "other"):
            self.assertNotIn(kind, part)
        self.assertRegex(line, self.ASKED % (2, 0))

    def test_asking_again_is_reported_with_what_it_read(self):
        self.account()
        get = Answers((ODD, PLAIN), GOOD, BARE)
        self.fetch(get)
        self.fetch(get)
        line = fi_cloudia.summary()
        self.assertTrue(line.startswith(self.HEAD % (1, 1, 0) + "; failed: "), line)
        self.assertRegex(line, self.ASKED % (1, 1))

    def test_no_asking_again_says_nothing_of_it(self):
        self.account()
        get = Answers(BARE, GOOD)
        self.fetch(get)
        self.fetch(get)
        line = fi_cloudia.summary()
        self.assertTrue(line.startswith(self.HEAD % (1, 1, 0) + "; failed: "), line)
        self.assertNotIn("asked again", line)

    def test_numbers_only(self):
        self.account()
        body = ("denied for %s" % USER).encode()
        self.fetch(Answers((body, PLAIN), (body, PLAIN), (body, PLAIN)))
        line = fi_cloudia.summary()
        for private in (USER, PASSWORD, "123456", "denied", fi_cloudia.NOT_AN_ARCHIVE):
            self.assertNotIn(private, line)


if __name__ == "__main__":
    unittest.main()
