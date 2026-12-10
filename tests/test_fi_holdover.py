"""A home that was read stays read when a later night cannot read it.

A watched tender is fetched every night, and the portal does not answer every night. A night
that could not read a home the drive already holds must not trade the earlier read for an
`external` home: the delivery keeps the drive's read, says what was tried tonight under
`held_over`, and reports the tender `unchanged`.

Tested without a drive: `deliver_graph`'s `json_at`, `upload` and `tender_archive` are replaced
by a dictionary that remembers what is on the drive and what was sent.
"""
import copy
import json
import os
import shutil
import sys
import tempfile
import unittest

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))

import deliver_fi
import deliver_graph

BASE = "dest/FI"
DATE = "2026-12-10"
RUN = "run-2026-12-10"
EARLIER_DATE = "2026-12-01"
EARLIER_RUN = "run-2026-12-01"
PID = "1"
FAILED = "the portal served its own page rather than the archive (7577 bytes)"


def home(pid=PID):
    return "%s/tenders/%s" % (BASE, pid)


def read_state(pid=PID):
    """The state a night that read the portal's archive left on the drive."""
    return {"pid": pid, "tool": "t", "facts": {"title": "Kiinteistön huolto"},
            "records": {"zip:Tarjouspyyntö.pdf": {"title": "Tarjouspyyntö.pdf",
                                                  "files": {"a" * 64: "Tarjouspyyntö.pdf"}}},
            "documents": {"a" * 64: {"name": "Tarjouspyyntö.pdf"}},
            "unreadable": {}}


def external_state(pid=PID):
    """Tonight's state for the same home when nothing could be read."""
    return {"pid": pid, "tool": "t", "facts": {"title": "Kiinteistön huolto"},
            "records": {}, "documents": {}, "unreadable": {}}


def read_index(pid=PID, via="portal"):
    index = {"pid": pid, "title": "Kiinteistön huolto", "documents_available": via,
             "documents": [{"name": "Tarjouspyyntö.pdf", "path": "doc/%s.md" % ("a" * 64)}],
             "portal": None, "manual": None, "date": EARLIER_DATE, "run_id": EARLIER_RUN}
    index[via] = {"status": "read", "reason": None}
    return index


def tonight_index(pid=PID, portal=None, manual=None):
    return {"pid": pid, "title": "Kiinteistön huolto", "documents_available": "external",
            "documents": [], "portal": portal, "manual": manual,
            "date": DATE, "run_id": RUN}


class Drive(object):
    """What the drive holds, and what this delivery sent to it."""

    def __init__(self, test):
        self.files = {}
        self.sent = []
        for name in ("json_at", "upload", "tender_archive"):
            test.addCleanup(setattr, deliver_graph, name, getattr(deliver_graph, name))
        deliver_graph.json_at = self.json_at
        deliver_graph.upload = self.upload
        deliver_graph.tender_archive = lambda contents: b"PK-archive"

    def put(self, path, body):
        self.files[path] = json.dumps(body).encode("utf-8")

    def json_at(self, drive, path, tok):
        blob = self.files.get(path)
        return json.loads(blob.decode("utf-8")) if blob is not None else None

    def upload(self, drive, path, data, tok):
        self.files[path] = data
        self.sent.append(path)

    def body(self, path):
        return json.loads(self.files[path].decode("utf-8"))


class Night(unittest.TestCase):
    """One night's output on disk, one drive, one delivery."""

    def setUp(self):
        self.out = tempfile.mkdtemp(prefix="fi-holdover-")
        self.addCleanup(shutil.rmtree, self.out, ignore_errors=True)
        self.drive = Drive(self)

    def write(self, rel, body):
        path = os.path.join(self.out, *rel.split("/"))
        os.makedirs(os.path.dirname(path), exist_ok=True)
        with open(path, "w", encoding="utf-8") as fh:
            json.dump(body, fh)

    def tonight(self, index, state, pid=PID):
        row = {"pid": pid, "status": "watched",
               "documents_available": index["documents_available"]}
        self.write("%s/day.json" % DATE, {"tenders": [row]})
        self.write("%s/changes.json" % DATE, {"tenders": [dict(row)]})
        self.write("tenders/%s/index.json" % pid, index)
        self.write("tenders/%s/state.json" % pid, state)

    def on_drive(self, index=None, state=None, pid=PID):
        if index is not None:
            self.drive.put("%s/index.json" % home(pid), index)
        if state is not None:
            self.drive.put("%s/state.json" % home(pid), state)
        self.drive.put("%s/seen.json" % home(pid),
                       {"first_seen": EARLIER_DATE, "last_seen": EARLIER_DATE,
                        "last_change": EARLIER_DATE})

    def deliver(self):
        self.drive.sent = []
        return deliver_fi.deliver(self.out, DATE, RUN, "drive", BASE, "tok")

    def home_sent(self, pid=PID):
        prefix = home(pid) + "/"
        return sorted(p[len(prefix):] for p in self.drive.sent if p.startswith(prefix))

    def change(self, pid=PID):
        return self.drive.body("%s/runs/%s.json" % (home(pid), DATE))

    def row(self, name, pid=PID):
        rows = self.drive.body("%s/%s/%s" % (BASE, DATE, name))["tenders"]
        return [r for r in rows if r["pid"] == pid][0]


class AnEarlierPortalReadIsKept(Night):
    """Tonight the portal failed; the drive holds a portal read and its state."""

    def setUp(self):
        super().setUp()
        self.earlier = read_index()
        self.on_drive(self.earlier, read_state())
        self.tonight(tonight_index(portal={"status": "failed", "reason": FAILED}),
                     external_state())
        self.done = self.deliver()
        self.held = {"portal": {"status": "failed", "reason": FAILED},
                     "date": DATE, "run_id": RUN}

    def test_only_the_index_seen_and_the_change_record_are_uploaded(self):
        self.assertEqual(self.home_sent(),
                         sorted(["index.json", "seen.json", "runs/%s.json" % DATE]))

    def test_the_drives_state_is_left_as_the_read_left_it(self):
        self.assertEqual(self.drive.body("%s/state.json" % home()), read_state())

    def test_the_uploaded_index_is_the_drives_own_but_for_held_over(self):
        sent = self.drive.body("%s/index.json" % home())
        self.assertEqual(sent["held_over"], self.held)
        rest = dict(sent)
        del rest["held_over"]
        self.assertEqual(rest, self.earlier)

    def test_the_index_still_describes_the_read(self):
        sent = self.drive.body("%s/index.json" % home())
        self.assertEqual(sent["documents_available"], "portal")
        self.assertEqual(sent["documents"], self.earlier["documents"])
        self.assertEqual((sent["date"], sent["run_id"]), (EARLIER_DATE, EARLIER_RUN))

    def test_the_change_record_is_unchanged_and_says_it_was_held_over(self):
        record = self.change()
        self.assertEqual(record["status"], "unchanged")
        self.assertEqual(record["held_over"], self.held)
        self.assertEqual(record["documents_available"], "portal")

    def test_the_day_and_the_changes_carry_the_drives_read_and_held_over(self):
        for name in ("day.json", "changes.json"):
            row = self.row(name)
            self.assertEqual(row["documents_available"], "portal", name)
            self.assertEqual(row["held_over"], self.held, name)

    def test_the_delivery_counts_it_held_and_unchanged(self):
        self.assertEqual(self.done["held"], 1)
        self.assertEqual(self.done["tally"]["unchanged"], 1)
        self.assertEqual(self.done["tally"]["new"], 0)
        self.assertEqual(self.done["tally"]["changed"], 0)


class ASkippedPortalAlsoKeepsTheRead(Night):
    """No account tonight is `skipped`, and the earlier read is kept all the same."""

    def test_skipped_is_held_over(self):
        self.on_drive(read_index(), read_state())
        skipped = {"status": "skipped", "reason": "no account"}
        self.tonight(tonight_index(portal=skipped), external_state())
        done = self.deliver()
        self.assertEqual(done["held"], 1)
        self.assertEqual(self.home_sent(),
                         sorted(["index.json", "seen.json", "runs/%s.json" % DATE]))
        held = self.drive.body("%s/index.json" % home())["held_over"]
        self.assertEqual(held, {"portal": skipped, "date": DATE, "run_id": RUN})
        self.assertEqual(self.change()["status"], "unchanged")


class AnEarlierManualReadIsKept(Night):
    """Documents a colleague downloaded by hand, then a night the folder could not be read."""

    def test_a_failed_manual_folder_keeps_the_manual_read(self):
        earlier = read_index(via="manual")
        earlier["portal"] = {"status": "failed", "reason": FAILED}
        self.on_drive(earlier, read_state())
        manual = {"status": "failed", "reason": "Graph refused the folder"}
        self.tonight(tonight_index(portal={"status": "failed", "reason": FAILED},
                                   manual=manual), external_state())
        done = self.deliver()
        self.assertEqual(done["held"], 1)
        self.assertEqual(self.home_sent(),
                         sorted(["index.json", "seen.json", "runs/%s.json" % DATE]))
        sent = self.drive.body("%s/index.json" % home())
        self.assertEqual(sent["documents_available"], "manual")
        self.assertEqual(sent["held_over"]["manual"], manual)
        self.assertEqual((sent["held_over"]["date"], sent["held_over"]["run_id"]), (DATE, RUN))
        record = self.change()
        self.assertEqual(record["status"], "unchanged")
        self.assertEqual(record["documents_available"], "manual")
        self.assertEqual(self.row("day.json")["documents_available"], "manual")


class DeliveredAsBefore(Night):
    """The homes the rule does not cover: no `held_over`, nothing counted held."""

    def assert_not_held(self, done):
        self.assertEqual(done["held"], 0)
        self.assertNotIn("held_over", self.change())
        for name in ("day.json", "changes.json"):
            self.assertNotIn("held_over", self.row(name), name)
        sent = "%s/index.json" % home()
        if sent in self.drive.sent:
            self.assertNotIn("held_over", self.drive.body(sent))

    def test_a_home_never_read(self):
        never = tonight_index(portal={"status": "failed", "reason": FAILED})
        never["date"], never["run_id"] = EARLIER_DATE, EARLIER_RUN
        self.on_drive(never, external_state())
        self.tonight(tonight_index(portal={"status": "failed", "reason": FAILED}),
                     external_state())
        done = self.deliver()
        self.assert_not_held(done)
        self.assertEqual(self.row("day.json")["documents_available"], "external")

    def test_a_home_whose_documents_moved_off_the_portal(self):
        self.on_drive(read_index(), read_state())
        self.tonight(tonight_index(portal=None, manual=None), external_state())
        done = self.deliver()
        self.assert_not_held(done)
        self.assertEqual(self.row("day.json")["documents_available"], "external")

    def test_a_home_the_drive_has_no_state_for(self):
        self.on_drive(read_index(), None)
        self.tonight(tonight_index(portal={"status": "failed", "reason": FAILED}),
                     external_state())
        done = self.deliver()
        self.assert_not_held(done)
        self.assertEqual(self.row("day.json")["documents_available"], "external")
        self.assertIn("state.json", self.home_sent())

    def test_a_home_with_nothing_on_the_drive(self):
        self.drive.files = {}
        self.tonight(tonight_index(portal={"status": "failed", "reason": FAILED}),
                     external_state())
        done = self.deliver()
        self.assert_not_held(done)

    def test_a_night_that_reads_the_portal_again(self):
        self.on_drive(read_index(), read_state())
        again = read_index()
        again["date"], again["run_id"] = DATE, RUN
        self.tonight(again, read_state())
        done = self.deliver()
        self.assert_not_held(done)
        self.assertEqual(self.change()["status"], "unchanged")


class Attempt(unittest.TestCase):
    """`attempt(index)`: tonight's failed or skipped read of an `external` home, else None."""

    def test_a_read_home_is_no_attempt(self):
        self.assertIsNone(deliver_fi.attempt(read_index()))
        self.assertIsNone(deliver_fi.attempt(read_index(via="manual")))

    def test_an_external_home_nobody_tried_is_no_attempt(self):
        self.assertIsNone(deliver_fi.attempt(tonight_index(portal=None, manual=None)))

    def test_a_failed_or_skipped_portal_is_an_attempt(self):
        for status in ("failed", "skipped"):
            tried = deliver_fi.attempt(
                tonight_index(portal={"status": status, "reason": "why"}))
            self.assertIsNotNone(tried, status)

    def test_a_failed_or_skipped_manual_folder_is_an_attempt(self):
        for status in ("failed", "skipped"):
            tried = deliver_fi.attempt(
                tonight_index(portal={"status": "failed", "reason": FAILED},
                              manual={"status": status, "reason": "why"}))
            self.assertIsNotNone(tried, status)


class HeldOver(unittest.TestCase):
    """`held_over(earlier, tried, date, run_id)`: the drive's index, plus tonight's attempt."""

    def test_the_earlier_index_with_tonights_attempt_beside_it(self):
        earlier = read_index()
        before = copy.deepcopy(earlier)
        tried = deliver_fi.attempt(
            tonight_index(portal={"status": "failed", "reason": FAILED}))
        out = deliver_fi.held_over(earlier, tried, DATE, RUN)
        self.assertEqual(out["held_over"],
                         {"portal": {"status": "failed", "reason": FAILED},
                          "date": DATE, "run_id": RUN})
        rest = dict(out)
        del rest["held_over"]
        self.assertEqual(rest, before)
        self.assertEqual(out["documents_available"], "portal")
        self.assertEqual((out["date"], out["run_id"]), (EARLIER_DATE, EARLIER_RUN))


if __name__ == "__main__":
    unittest.main()
