"""Following robots.txt, and leaving sites alone that don't answer. Nothing here uses the network."""
import io
import unittest
import urllib.error
from unittest import mock

from jobboard import web
from jobboard.web import Blocked, Failed, Gone, Robots, Web


class RobotsTxt(unittest.TestCase):
    def test_empty_disallow_allows_everything(self):
        self.assertTrue(Robots("User-Agent: *\r\nDisallow:\r\n").allows("/careers/list"))

    def test_disallow_all(self):
        self.assertFalse(Robots("User-agent: LinkedInBot\nAllow: /v1/\nUser-agent: *\nDisallow: /").allows("/v1/companies/"))

    def test_an_empty_line_does_not_undo_the_others(self):
        self.assertFalse(Robots("User-agent: *\nDisallow: /\nDisallow: # a note").allows("/jobs"))

    def test_an_empty_rule_ends_the_list_of_agents(self):
        robots = Robots("User-agent: *\nDisallow:\n\nUser-agent: OtherBot\nDisallow: /")
        self.assertTrue(robots.allows("/jobs"))

    def test_longest_rule_wins_and_wildcards_work(self):
        robots = Robots("User-agent: *\nDisallow: /wp-admin/\nAllow: /wp-admin/admin-ajax.php\nDisallow: /*?utm_*\nDisallow: /*.pdf$\nCrawl-delay: 5")
        self.assertFalse(robots.allows("/wp-admin/x"))
        self.assertTrue(robots.allows("/wp-admin/admin-ajax.php"))
        self.assertFalse(robots.allows("/jobs?utm_source=a"))
        self.assertTrue(robots.allows("/jobs?page=2"))
        self.assertFalse(robots.allows("/ad.pdf"))
        self.assertTrue(robots.allows("/ad.pdf?x=1"))
        self.assertEqual(robots.delay, 5)

    def test_rules_for_this_robot_come_before_the_general_ones(self):
        self.assertFalse(Robots("User-agent: *\nDisallow:\nUser-agent: SudburyJobBoard\nDisallow: /").allows("/"))


class Requests(unittest.TestCase):
    def setUp(self):
        self.asked, self.pages = [], {}
        for target, new in (("urllib.request.urlopen", self.open), ("time.sleep", lambda seconds: None)):
            patch = mock.patch.object(web.urllib.request if "urlopen" in target else web.time, target.rsplit(".", 1)[1], new)
            patch.start()
            self.addCleanup(patch.stop)
        self.web = Web(pause=0)

    def open(self, request, timeout):
        self.asked.append(request.full_url)
        page = self.pages.get(request.full_url, 404)
        if isinstance(page, int):
            raise urllib.error.HTTPError(request.full_url, page, "", {}, io.BytesIO())
        response = mock.MagicMock()
        response.__enter__.return_value.read.return_value = page
        response.__enter__.return_value.headers.get.return_value = None
        return response

    def test_a_page_is_read(self):
        self.pages["https://a.example/jobs"] = b"jobs"
        self.assertEqual(self.web.text("https://a.example/jobs"), "jobs")
        self.assertEqual(self.asked, ["https://a.example/robots.txt", "https://a.example/jobs"])

    def test_robots_txt_is_obeyed(self):
        self.pages |= {"https://a.example/robots.txt": b"User-agent: *\nDisallow: /", "https://a.example/jobs": b"jobs"}
        with self.assertRaises(Blocked):
            self.web.text("https://a.example/jobs")
        self.assertEqual(self.asked, ["https://a.example/robots.txt"])

    def test_refusals_are_final(self):
        for status, problem in {403: Blocked, 429: Blocked, 404: Gone, 405: Failed}.items():
            with self.subTest(status):
                self.asked.clear()
                self.web, self.pages = Web(pause=0), {"https://a.example/jobs": status}
                with self.assertRaises(problem):
                    self.web.text("https://a.example/jobs")
                self.assertEqual(self.asked.count("https://a.example/jobs"), 1)

    def test_a_site_that_asks_for_fewer_requests_gets_none(self):
        self.pages = {"https://a.example/1": 429, "https://a.example/2": b"jobs", "https://b.example/": b"jobs"}
        for page in ("1", "2", "2"):
            with self.assertRaises(Blocked):
                self.web.text(f"https://a.example/{page}")
        self.assertEqual(self.asked, ["https://a.example/robots.txt", "https://a.example/1"])
        self.assertEqual(self.web.text("https://b.example/"), "jobs")

    def test_one_refused_page_does_not_close_the_site(self):
        self.pages = {"https://a.example/1": 403, "https://a.example/2": b"jobs", "https://a.example/3": 404}
        with self.assertRaises(Blocked):
            self.web.text("https://a.example/1")
        for _ in range(3):
            with self.assertRaises(Gone):
                self.web.text("https://a.example/3")
        self.assertEqual(self.web.text("https://a.example/2"), "jobs")

    def test_a_bot_check_is_left_alone(self):
        self.pages["https://a.example/jobs"] = b"<title>Just a moment...</title>"
        with self.assertRaises(Blocked):
            self.web.text("https://a.example/jobs")

    def test_a_site_that_is_down_is_soon_left_alone(self):
        self.pages = {"https://a.example/robots.txt": 503}
        for _ in range(5):
            with self.assertRaises(Failed):
                self.web.text("https://a.example/jobs")
        self.assertEqual(len(self.asked), 6)  # two rounds of three tries


if __name__ == "__main__":
    unittest.main()
