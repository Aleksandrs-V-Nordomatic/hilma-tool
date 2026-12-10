"""The documents a colleague downloaded by hand and put beside the tender, read like a portal's.

A tender whose documents sit on a portal this tool cannot open stays `external`, and its card
rests on the buyer's description. The radar gives such a card a folder in the library,

    <GRAPH_DEST_ROOT>/FI/tenders/<pid>/raw documents/

and asks a colleague who can open the portal to drop the files that matter there. This module
reads that folder on every fetch of the tender. When it holds anything besides the radar's own
note, the files become the home's documents exactly as a portal's archive would, and the tender
is `documents_available: manual`: read, and read from files a person chose.

THE FOLDER IS READ, NEVER WRITTEN. Who creates it, and what the note in it says, is the radar's
business. This module only lists it and downloads what it holds, with the Graph credential the
delivery already uses. A run without that credential skips the step, and so does every test.

AN EMPTY FOLDER IS THE ORDINARY ANSWER. Most such tenders never get files, so a missing folder,
an empty one, or one holding only the note returns None and the tender stays `external`
without a reason on its index. Only a folder that holds files and could not be read is a
failure worth recording.

THE RUN'S LOG IS PUBLIC, so this module prints counts and nothing else.
"""
import hashlib
import json
import os

import country
import deliver_graph

FOLDER = "raw documents"

# The radar's own note in the folder, telling a colleague what to put there. Not a document.
NOTE = "README.txt"

# What one tender may take from the folder: the same ceiling a portal's archive has.
MAX_BYTES = 1024 * 1024 * 1024

COUNTS = {"read": 0, "failed": 0}


def applies():
    """Whether this run holds the coordinates to read the library at all."""
    return bool((os.environ.get("GRAPH_DRIVE_ID") or "").strip())


def folder_path(pid):
    """The tender's `raw documents` folder, as a drive path."""
    base = country.destination(os.environ.get("GRAPH_DEST_ROOT"), "FI")
    return "%s/tenders/%s/%s" % (base, pid, FOLDER)


def graph_children(drive, path, tok):
    """Every item directly under `path`, following Graph's pages. [] when the folder is absent."""
    url = "%s/drives/%s/root:/%s:/children" % (deliver_graph.GRAPH, drive,
                                                deliver_graph.escaped(path))
    items = []
    while url:
        body = deliver_graph.get(url, tok)
        if not body:
            return items
        page = json.loads(body.decode("utf-8"))
        items.extend(page.get("value") or [])
        url = page.get("@odata.nextLink")
    return items


def graph_readers():
    """`children(path)` and `read(item)` against the library, with one token for the tender."""
    drive = deliver_graph.env("GRAPH_DRIVE_ID")
    tok = deliver_graph.graph_token()

    def children(path):
        return graph_children(drive, path, tok)

    def read(item):
        return deliver_graph.get("%s/drives/%s/items/%s/content"
                                 % (deliver_graph.GRAPH, drive, item["id"]), tok)

    return children, read


def files_under(children, path, prefix=""):
    """`(member, item)` for every file below `path`, subfolders walked, the note left out.

    `member` is the file's path inside the folder, so two files of one name in two subfolders
    stay two documents.
    """
    out = []
    for item in sorted(children(path), key=lambda i: i.get("name") or ""):
        name = item.get("name") or ""
        member = prefix + name
        if "folder" in item:
            out.extend(files_under(children, "%s/%s" % (path, name), member + "/"))
        elif member != NOTE:
            out.append((member, item))
    return out


def store(home, files, read):
    """The files written under `originals/` as `fi_fetch.store` writes a portal's.

    Returns `(records, bytes, reason)`.
    """
    import fi_fetch                            # imported here: fi_fetch imports this module

    originals = os.path.join(home, "originals")
    os.makedirs(originals, exist_ok=True)
    records, seen, total = [], set(), 0
    for member, item in files:
        payload = read(item)
        if payload is None:
            return [], 0, "a file in the folder could not be read"
        total += len(payload)
        if total > MAX_BYTES:
            return [], 0, "the folder holds more than the %d MB a tender may take" % (
                MAX_BYTES // 1048576)
        filename = fi_fetch._safe(member)
        stem, dot, ext = filename.rpartition(".")
        n = 1
        while filename.casefold() in seen:
            n += 1
            filename = "%s (%d)%s%s" % (stem or filename, n, dot, ext)
        seen.add(filename.casefold())
        with open(os.path.join(originals, filename), "wb") as fh:
            fh.write(payload)
        records.append({
            "id": "manual:%s" % member,
            "title": member,
            "type_code": None,
            "subtype": None,
            "section": "current",
            # Graph dates a file by its upload, not by when the buyer published it.
            "publish_date": None,
            "catalogued": True,
            "member": member,
            # The file's own page in the library: the one address a reader of the card can open.
            "download": item.get("webUrl"),
            "files": [{"filename": filename,
                       "path": "originals/%s" % filename,
                       "original_name": member.rsplit("/", 1)[-1],
                       "sha256": hashlib.sha256(payload).hexdigest(),
                       "bytes": len(payload)}],
        })
    return records, total, None


def fetch_into(home, row, children=None, read=None):
    """Read one tender's `raw documents` folder into its home. Never raises.

    Returns None when there is nothing to read, otherwise
    `{"status": "read"|"failed", "reason", "records", "bytes", "files"}`.
    `children(path)` and `read(item)` stand in for Graph in a test.
    """
    if children is None and not applies():
        return None
    out = {"status": "failed", "reason": None, "records": [], "bytes": 0,
           "files": 0}
    try:
        if children is None:
            children, read = graph_readers()
        files = files_under(children, folder_path(row["pid"]))
        if not files:
            return None
        records, total, reason = store(home, files, read)
        if reason is None:
            COUNTS["read"] += 1
            return dict(out, status="read", records=records, bytes=total, files=len(records))
    except SystemExit as exc:                  # deliver_graph refuses with SystemExit
        reason = "the library could not be read: %s" % str(exc)[:120]
    except Exception as exc:                   # a tender must not lose the night
        reason = "the folder step failed: %s" % type(exc).__name__
    COUNTS["failed"] += 1
    return dict(out, reason=reason)


def summary():
    """One line for the public log: counts only, or None when no folder held anything."""
    if not any(COUNTS.values()):
        return None
    return "raw documents: %(read)d read, %(failed)d failed" % COUNTS
