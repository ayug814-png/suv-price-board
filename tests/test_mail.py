"""The way of an alert email: from the website's storage to the search, and out of the storage once it's read."""
import contextlib
import io
import json
import tempfile
import unittest
from pathlib import Path
from unittest import mock
from urllib.parse import unquote

import cloud_sync
import jobs
from jobboard import search
from tests.test_alerts import FROM_INDEED, FROM_LINKEDIN, INDEED, LINKEDIN, email

READ, UNKNOWN, OTHER, LATE = "mail/1-a", "mail/2-b", "mail/3-c", "mail/4-d"


class Mail(unittest.TestCase):
    def setUp(self):
        folder = tempfile.TemporaryDirectory()
        self.addCleanup(folder.cleanup)
        root = Path(folder.name)
        for module, name, path in ((cloud_sync, "DATA", root / "data"), (cloud_sync, "MAIL", root / "data" / "mail"), (cloud_sync, "PULLED", root / "data" / ".pulled.json"),
                                   (cloud_sync, "FILES", {"jobs_state.json": root / "data" / "jobs_state.json", "jobs.html": root / "jobs.html"}),
                                   (jobs, "STATE", root / "data" / "jobs_state.json"), (jobs, "MAIL", root / "data" / "mail"), (jobs, "BOARD", root / "jobs.html")):
            self.enterContext(mock.patch.object(module, name, path))
        self.stored = {READ: email(FROM_INDEED, INDEED), UNKNOWN: email(FROM_LINKEDIN, "https://www.linkedin.com/comm/jobs/view/4100000001/"), OTHER: b"", "mail/../../x": b"no", "search_start.json": b"{}"}
        self.enterContext(mock.patch.object(cloud_sync, "api", self.api))
        self.log = self.enterContext(contextlib.redirect_stdout(io.StringIO()))

    def api(self, method, path, body=None, content_type=None):
        """A stand-in for Cloudflare's storage."""
        if path.startswith("/storage/kv/namespaces?"):
            return json.dumps({"result": [{"title": cloud_sync.NAMESPACE, "id": "id"}]}).encode()
        if path == "/storage/kv/namespaces/id/keys?prefix=mail%2F":
            return json.dumps({"result": [{"name": name} for name in self.stored if name.startswith("mail/")]}).encode()
        name = unquote(path.removeprefix("/storage/kv/namespaces/id/values/"))
        if method == "GET":
            return self.stored.get(name)
        if method == "PUT":
            self.stored[name] = body
        else:
            self.stored.pop(name)

    def search(self, *options):
        class Site:
            id, name, home, own, complete, keeps = "site", "Some site", "https://site.example/", False, False, None
            search = staticmethod(lambda web: [])

        with mock.patch.object(search, "SOURCES", [Site]):
            jobs.main(options)

    def test_an_email_is_deleted_once_it_has_been_read(self):
        cloud_sync.pull()
        self.stored[LATE] = email(FROM_LINKEDIN, LINKEDIN)  # comes in during the search
        self.search()
        cloud_sync.push()
        self.assertEqual({name for name in self.stored if name.startswith("mail/")}, {UNKNOWN, LATE, "mail/../../x"})
        board = json.loads(self.stored["jobs_state.json"])["board"]
        self.assertEqual({job["employer"] for job in board["show"]}, {"Northern Pumps Ltd.", "Nickel Works - North"})
        self.assertNotIn(b"PERSONAL", self.stored["jobs_state.json"] + self.stored["jobs.html"])

    def test_the_public_log_names_no_one(self):
        for sender, shown in (("forwarding-noreply@google.com", "google.com"), ("donotreply@jobalert.indeed.com", "jobalert.indeed.com"), ("me@private.example", "someone else"), ("x@notgoogle.com", "someone else"), ("", "someone else")):
            self.stored["latest_email.json"] = json.dumps({"at": "2026-12-30T21:30:00.000Z", "from": sender, "what": "what became of it"}).encode()
            cloud_sync.pull()
            self.assertTrue(self.log.getvalue().endswith(f"latest email: 2026-12-30T21:30:00.000Z, from {shown} (what became of it)\n"))
            self.assertNotIn("@", self.log.getvalue())

    def test_a_skipped_search_leaves_them(self):
        cloud_sync.pull()
        self.search()
        cloud_sync.push()
        self.stored[LATE] = email(FROM_LINKEDIN, LINKEDIN)
        cloud_sync.pull()
        self.search()  # the same 4-hour slot
        cloud_sync.push()
        self.assertIn(LATE, self.stored)
        cloud_sync.pull()
        self.search("--force")
        cloud_sync.push()
        self.assertNotIn(LATE, self.stored)
        self.assertEqual(len(json.loads(self.stored["jobs_state.json"])["board"]["show"]), 4)


if __name__ == "__main__":
    unittest.main()
