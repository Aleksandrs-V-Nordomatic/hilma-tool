"""The folder a colleague fills by hand, without Graph, a library or the network.

Under test, through `fi_manual.fetch_into` and its fakes for Graph: which files in
`tenders/<pid>/raw documents/` are documents, how each becomes a record shaped like an archive
member, that a missing, empty or note-only folder is the ordinary answer, that a folder that
could not be read is a failure with a reason and never an exception, and that the log carries
counts only.
"""
import hashlib
import itertools
import os
import shutil
import sys
import tempfile
import unittest
from unittest import mock

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))

import country
import fi_manual

PID = "990001"
ROOT = "lib/work"
_IDS = itertools.count(1)


def item(name, data=None, url=None, folder=False):
    """A Graph drive item. A file carries its bytes beside it for the fake `read`."""
    out = {"name": name, "id": "item-%d" % next(_IDS)}
    if folder:
        out["folder"] = {}
    if url is not None:
        out["webUrl"] = url
    if data is not None:
        out["_data"] = data
    return out


class Library(object):
    """A fake library: `tree` maps a path inside the folder ('' for its top) to its items."""

    def __init__(self, base, tree):
        self.base = base.strip("/")
        self.tree = tree
        self.asked = []
        self.reads = []

    def children(self, path):
        self.asked.append(path)
        path = path.strip("/")
        if path == self.base:
            inside = ""
        elif path.startswith(self.base + "/"):
            inside = path[len(self.base) + 1:]
        else:
            return []
        return [dict(i) for i in self.tree.get(inside, [])]

    def read(self, entry):
        self.reads.append(entry.get("name"))
        for items in self.tree.values():
            for i in items:
                if i["id"] == entry.get("id"):
                    return i.get("_data")
        return None


class Reset(unittest.TestCase):
    def setUp(self):
        self.home = tempfile.mkdtemp(prefix="fi-manual-")
        self.addCleanup(shutil.rmtree, self.home, ignore_errors=True)
        env = mock.patch.dict(os.environ, {"GRAPH_DEST_ROOT": ROOT, "GRAPH_DRIVE_ID": "drive-1"})
        env.start()
        self.addCleanup(env.stop)
        self._counts = dict(fi_manual.COUNTS)
        self.addCleanup(fi_manual.COUNTS.update, self._counts)
        fi_manual.COUNTS.update(read=0, failed=0)
        self._max = fi_manual.MAX_BYTES
        self.addCleanup(setattr, fi_manual, "MAX_BYTES", self._max)
        self.row = {"pid": PID, "documents_available": "external"}

    def library(self, tree):
        return Library(fi_manual.folder_path(PID), tree)

    def fetch(self, tree):
        lib = self.library(tree)
        return fi_manual.fetch_into(self.home, self.row, children=lib.children, read=lib.read)

    def originals(self):
        where = os.path.join(self.home, "originals")
        return sorted(os.listdir(where)) if os.path.isdir(where) else []

    def by_id(self, out):
        return {r["id"]: r for r in out["records"]}


class Names(unittest.TestCase):
    def test_the_folder_and_the_note(self):
        self.assertEqual(fi_manual.FOLDER, "raw documents")
        self.assertEqual(fi_manual.NOTE, "README.txt")

    def test_a_tender_may_take_one_gigabyte(self):
        self.assertIsInstance(fi_manual.MAX_BYTES, int)
        self.assertIn(fi_manual.MAX_BYTES, (10 ** 9, 1 << 30))


class Applies(unittest.TestCase):
    def test_without_a_drive_the_step_is_skipped(self):
        with mock.patch.dict(os.environ, {}):
            os.environ.pop("GRAPH_DRIVE_ID", None)
            self.assertFalse(fi_manual.applies())

    def test_a_blank_drive_is_no_drive(self):
        for blank in ("", "   "):
            with self.subTest(blank=repr(blank)), \
                    mock.patch.dict(os.environ, {"GRAPH_DRIVE_ID": blank}):
                self.assertFalse(fi_manual.applies())

    def test_a_drive_turns_it_on(self):
        with mock.patch.dict(os.environ, {"GRAPH_DRIVE_ID": "b!abc"}):
            self.assertTrue(fi_manual.applies())


class FolderPath(unittest.TestCase):
    def test_the_folder_sits_in_the_tenders_home(self):
        with mock.patch.dict(os.environ, {"GRAPH_DEST_ROOT": "lib/work"}):
            self.assertEqual(fi_manual.folder_path("36616"),
                             "lib/work/FI/tenders/36616/raw documents")

    def test_surrounding_slashes_are_stripped(self):
        with mock.patch.dict(os.environ, {"GRAPH_DEST_ROOT": "/lib/work/"}):
            self.assertEqual(fi_manual.folder_path("old-123"),
                             "lib/work/FI/tenders/old-123/raw documents")

    def test_a_root_already_naming_a_country_is_refused(self):
        for root in ("lib/work/FI", "lib/work/LV"):
            with self.subTest(root=root), mock.patch.dict(os.environ, {"GRAPH_DEST_ROOT": root}):
                with self.assertRaises(country.Mismatch):
                    fi_manual.folder_path(PID)


class Skipped(Reset):
    def test_no_drive_and_no_fake_touches_nothing(self):
        os.environ.pop("GRAPH_DRIVE_ID", None)
        reads = []
        out = fi_manual.fetch_into(self.home, self.row, read=lambda i: reads.append(i) or b"x")
        self.assertIsNone(out)
        self.assertEqual(reads, [])
        self.assertEqual(os.listdir(self.home), [])


class TheOrdinaryAnswer(Reset):
    def test_a_missing_folder_is_none(self):
        out = fi_manual.fetch_into(self.home, self.row, children=lambda p: [],
                                   read=lambda i: self.fail("nothing to read"))
        self.assertIsNone(out)
        self.assertEqual(self.originals(), [])

    def test_an_empty_folder_is_none(self):
        self.assertIsNone(self.fetch({"": []}))
        self.assertEqual(self.originals(), [])

    def test_a_folder_holding_only_the_note_is_none(self):
        self.assertIsNone(self.fetch({"": [item("README.txt", b"Put the files here.")]}))
        self.assertEqual(self.originals(), [])


class Read(Reset):
    def test_one_file_is_one_record_written_under_originals(self):
        data = b"%PDF-1.7 Rakennusautomaatio"
        url = "https://example.sharepoint.com/lib/raw%20documents/Tarjouspyynto.pdf"
        out = self.fetch({"": [item("Tarjouspyynto.pdf", data, url=url)]})
        self.assertEqual(out["status"], "read")
        self.assertIsNone(out["reason"])
        self.assertEqual(out["files"], 1)
        self.assertEqual(out["bytes"], len(data))
        self.assertEqual(len(out["records"]), 1)
        record = out["records"][0]
        self.assertEqual(record["id"], "manual:Tarjouspyynto.pdf")
        self.assertEqual(record["title"], "Tarjouspyynto.pdf")
        self.assertEqual(record["member"], "Tarjouspyynto.pdf")
        self.assertEqual(record["section"], "current")
        self.assertIsNone(record["publish_date"])
        self.assertIs(record["catalogued"], True)
        self.assertEqual(record["download"], url)
        self.assertEqual(len(record["files"]), 1)
        f = record["files"][0]
        self.assertEqual(f["filename"], "Tarjouspyynto.pdf")
        self.assertEqual(f["path"], "originals/Tarjouspyynto.pdf")
        self.assertEqual(f["original_name"], "Tarjouspyynto.pdf")
        self.assertEqual(f["sha256"], hashlib.sha256(data).hexdigest())
        self.assertEqual(f["bytes"], len(data))
        with open(os.path.join(self.home, "originals", f["filename"]), "rb") as fh:
            self.assertEqual(fh.read(), data)

    def test_the_note_at_the_top_is_not_a_document(self):
        out = self.fetch({"": [item("README.txt", b"note"), item("a.pdf", b"%PDF-1")]})
        self.assertEqual(out["status"], "read")
        self.assertEqual(list(self.by_id(out)), ["manual:a.pdf"])
        self.assertEqual(out["files"], 1)
        self.assertEqual(out["bytes"], 6)
        self.assertEqual(self.originals(), ["a.pdf"])

    def test_files_in_subfolders_are_documents_keyed_by_their_path(self):
        tree = {"": [item("Liitteet", folder=True), item("top.docx", b"PK-top")],
                "Liitteet": [item("Piirustukset", folder=True), item("hinta.xlsx", b"PK-x")],
                "Liitteet/Piirustukset": [item("pohja.pdf", b"%PDF-p")]}
        out = self.fetch(tree)
        self.assertEqual(out["status"], "read")
        records = self.by_id(out)
        self.assertEqual(sorted(records), ["manual:Liitteet/Piirustukset/pohja.pdf",
                                           "manual:Liitteet/hinta.xlsx", "manual:top.docx"])
        deep = records["manual:Liitteet/Piirustukset/pohja.pdf"]
        self.assertEqual(deep["member"], "Liitteet/Piirustukset/pohja.pdf")
        self.assertEqual(deep["title"], "Liitteet/Piirustukset/pohja.pdf")
        self.assertEqual(deep["files"][0]["original_name"], "pohja.pdf")
        self.assertEqual(out["files"], 3)
        self.assertEqual(out["bytes"], len(b"PK-top") + len(b"PK-x") + len(b"%PDF-p"))
        for r in out["records"]:
            path = os.path.join(self.home, *r["files"][0]["path"].split("/"))
            self.assertTrue(os.path.isfile(path), path)

    def test_a_note_in_a_subfolder_is_a_document(self):
        tree = {"": [item("sub", folder=True)], "sub": [item("README.txt", b"buyer's readme")]}
        out = self.fetch(tree)
        self.assertEqual(out["status"], "read")
        self.assertEqual(list(self.by_id(out)), ["manual:sub/README.txt"])

    def test_the_same_name_twice_is_kept_twice(self):
        tree = {"": [item("A", folder=True), item("B", folder=True)],
                "A": [item("spec.pdf", b"%PDF-A")], "B": [item("spec.pdf", b"%PDF-BB")]}
        out = self.fetch(tree)
        self.assertEqual(out["status"], "read")
        self.assertEqual(self.originals(), ["spec (2).pdf", "spec.pdf"])
        records = self.by_id(out)
        self.assertEqual(sorted(records), ["manual:A/spec.pdf", "manual:B/spec.pdf"])
        names = sorted(r["files"][0]["filename"] for r in out["records"])
        self.assertEqual(names, ["spec (2).pdf", "spec.pdf"])
        for key, data in (("manual:A/spec.pdf", b"%PDF-A"), ("manual:B/spec.pdf", b"%PDF-BB")):
            f = records[key]["files"][0]
            self.assertEqual(f["original_name"], "spec.pdf")
            self.assertEqual(f["path"], "originals/" + f["filename"])
            self.assertEqual(f["sha256"], hashlib.sha256(data).hexdigest())
            with open(os.path.join(self.home, "originals", f["filename"]), "rb") as fh:
                self.assertEqual(fh.read(), data)

    def test_a_finnish_name_survives(self):
        data = "Tarjouspyyntö".encode("utf-8")
        out = self.fetch({"": [item("Hinnoittelulomake ä ö.xlsx", data)]})
        self.assertEqual(out["status"], "read")
        f = out["records"][0]["files"][0]
        self.assertEqual(f["original_name"], "Hinnoittelulomake ä ö.xlsx")
        self.assertTrue(os.path.isfile(os.path.join(self.home, "originals", f["filename"])))

    def test_exactly_the_limit_is_read(self):
        fi_manual.MAX_BYTES = 10
        out = self.fetch({"": [item("a.bin", b"12345"), item("b.bin", b"67890")]})
        self.assertEqual(out["status"], "read")
        self.assertEqual(out["bytes"], 10)


class Failed(Reset):
    def assertFailed(self, out):
        self.assertIsNotNone(out)
        self.assertEqual(out["status"], "failed")
        self.assertIsInstance(out["reason"], str)
        self.assertTrue(out["reason"].strip())
        self.assertEqual(out["records"], [])
        self.assertEqual(out["bytes"], 0)
        self.assertEqual(out["files"], 0)

    def test_a_file_that_would_not_download(self):
        lib = self.library({"": [item("a.pdf", b"%PDF-1"), item("b.pdf", None)]})
        out = fi_manual.fetch_into(self.home, self.row, children=lib.children, read=lib.read)
        self.assertFailed(out)

    def test_graph_refusing_the_listing_is_a_failure_not_an_exception(self):
        def refused(path):
            raise RuntimeError("403 Forbidden")
        out = fi_manual.fetch_into(self.home, self.row, children=refused,
                                   read=lambda i: b"never")
        self.assertFailed(out)

    def test_graph_refusing_a_subfolder_is_a_failure(self):
        lib = self.library({"": [item("a.pdf", b"%PDF-1"), item("sub", folder=True)]})
        base = lib.base

        def children(path):
            if path.strip("/") != base:
                raise OSError("connection reset")
            return lib.children(path)
        out = fi_manual.fetch_into(self.home, self.row, children=children, read=lib.read)
        self.assertFailed(out)

    def test_a_read_that_raises_is_a_failure(self):
        lib = self.library({"": [item("a.pdf", b"%PDF-1")]})

        def read(entry):
            raise OSError("timed out")
        out = fi_manual.fetch_into(self.home, self.row, children=lib.children, read=read)
        self.assertFailed(out)

    def test_more_than_the_limit_is_a_failure(self):
        fi_manual.MAX_BYTES = 9
        out = self.fetch({"": [item("a.bin", b"12345"), item("b.bin", b"67890")]})
        self.assertFailed(out)


class Counts(Reset):
    def test_nothing_happened_says_nothing(self):
        self.assertIsNone(fi_manual.summary())

    def test_a_read_and_a_failure_are_counted(self):
        self.fetch({"": [item("a.pdf", b"%PDF-1")]})
        self.assertEqual(fi_manual.COUNTS, {"read": 1, "failed": 0})
        self.assertEqual(fi_manual.summary(), "raw documents: 1 read, 0 failed")
        self.fetch({"": [item("b.pdf", None)]})
        self.assertEqual(fi_manual.COUNTS, {"read": 1, "failed": 1})
        self.assertEqual(fi_manual.summary(), "raw documents: 1 read, 1 failed")

    def test_only_failures(self):
        def refused(path):
            raise RuntimeError("401")
        fi_manual.fetch_into(self.home, self.row, children=refused, read=lambda i: None)
        fi_manual.fetch_into(self.home, self.row, children=refused, read=lambda i: None)
        self.assertEqual(fi_manual.summary(), "raw documents: 0 read, 2 failed")

    def test_the_line_carries_no_tender_and_no_file(self):
        self.fetch({"": [item("Salainen-tarjous.pdf", b"%PDF-1")]})
        line = fi_manual.summary()
        self.assertNotIn(PID, line)
        self.assertNotIn("Salainen", line)


if __name__ == "__main__":
    unittest.main()
