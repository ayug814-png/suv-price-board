"""Putting jobs together from several sites' ads, and the rules for what goes on the board."""
import unittest
from datetime import datetime, timedelta, timezone
from unittest import mock

from jobboard import page, search
from jobboard.sources import ad
from jobboard.web import Blocked, Failed, Gone

NOW = datetime(2026, 12, 30, 20, 0, tzinfo=timezone.utc)
LONG = "A mechanical role on mining projects in Sudbury. " * 50  # a full ad, not a short rewrite


class FakeSource:
    def __init__(self, id, name, ads=(), own=True, complete=True, keeps=None, details=None):
        self.id, self.name, self.own, self.complete, self.keeps = id, name, own, own and complete, keeps
        self.ads, self.details, self.problem, self.reads = list(ads), details or {}, None, []

    def search(self, web):
        if self.problem:
            raise self.problem
        return self.ads

    def read(self, web, found):
        self.reads.append(found["url"])
        details = self.details.get(found["url"], {})
        if isinstance(details, Exception):
            raise details
        return details


def job(title, employer, url, where="Sudbury, ON", **more):
    return ad(title, employer, where, url, **more)


class SearchCase(unittest.TestCase):
    def run_search(self, *sources, state=None, now=NOW, mail=()):
        self.state = {} if state is None else state
        with mock.patch.object(search, "SOURCES", list(sources)):
            return search.search(self.state, web=None, now=now, log=lambda line: None, mail=mail)

    def titles(self, result, part="show"):
        return [f"{job['employer']}: {job['title']}" for job in result[part]]


class Combining(SearchCase):
    def test_copies_of_a_job_become_one_with_the_employers_link_first(self):
        own = FakeSource("jlr", "J.L. Richards", [job("Mechanical Engineer - Mining", "J.L. Richards", "https://own/1", posted="2026-11-25",
                                                      text="5+ years of experience. Salary range: $87,000 - $120,000")])
        site = FakeSource("jobsinthenorth", "Jobs in the North", [job("Mechanical Engineer (Mining)", "J.L. Richards & Associates Limited", "https://ca.indeed.com/2", posted="2026-12-28")], own=False)
        shown, = self.run_search(site, own)["show"]
        self.assertEqual([link["name"] for link in shown["links"]], ["J.L. Richards", "Indeed"])
        self.assertEqual((shown["title"], shown["posted"], shown["employer"]), ("Mechanical Engineer - Mining", "2026-11-25", "J.L. Richards"))

    def test_two_openings_on_an_employers_own_site_stay_apart(self):
        own = FakeSource("wsp", "WSP", [job("Mechanical Designer", "WSP", "https://own/1", text="Salary: $95,000 - $120,000"), job("Mechanical Designer", "WSP", "https://own/2", text="Salary: $95,000 - $120,000")])
        self.assertEqual(len(self.run_search(own)["show"]), 2)

    def test_a_job_that_left_the_employers_own_list_is_closed(self):
        own = FakeSource("vale", "Vale", [])
        site = FakeSource("jobsinthenorth", "Jobs in the North", [job("Mechanical Engineer", "Vale Base Metals", "https://a/1", posted="2026-12-20")], own=False)
        self.assertEqual(self.titles(self.run_search(own, site)), [])

    def test_but_not_when_that_list_has_never_been_read(self):
        own = FakeSource("vale", "Vale", [])
        own.problem = Blocked("no robots")
        site = FakeSource("jobsinthenorth", "Jobs in the North", [job("Mechanical Engineer", "Vale Base Metals", "https://a/1", posted="2026-12-20")], own=False)
        self.assertEqual(self.titles(self.run_search(own, site)), ["Vale: Mechanical Engineer"])

    def test_short_rewrites_of_a_known_job_are_dropped(self):
        talent = FakeSource("talent", "Talent.com", [job("Mechanical Designer", "Fluor Corporation", "https://t/1")], own=False, details={"https://t/1": {"text": LONG + "\nSalary $47 - $57 per hour"}})
        trabajo = FakeSource("trabajo", "Trabajo", [job("Mining Mechanical Design Specialist", "Fluor", "https://r/1"), job("Mechanical Engineer, Plants", "Acme Ltd.", "https://r/2")], own=False,
                             details={"https://r/1": {"text": "TRS is seeking a designer."}, "https://r/2": {"text": "Acme needs an engineer. Salary $100,000 a year"}})
        self.assertEqual(sorted(self.titles(self.run_search(talent, trabajo))), ["Acme Ltd.: Mechanical Engineer, Plants", "Fluor: Mechanical Designer"])

    def test_a_job_site_named_as_the_employer(self):
        own = FakeSource("exp", "EXP", [])
        trabajo = FakeSource("trabajo", "Trabajo", [job("Junior Mining Mechanical Designer", "Careermine", "https://r/1"), job("Mechanical Engineer", "Careermine", "https://r/2")], own=False,
                             details={"https://r/1": {"text": "EXP is seeking a Junior Mechanical Drafter in Sudbury."}, "https://r/2": {"text": "Acme Mining is seeking an engineer. Salary $120,000 a year."}})
        self.assertEqual(self.titles(self.run_search(own, trabajo)), ["Acme Mining: Mechanical Engineer"])

    def test_an_ad_without_an_employer_stays(self):
        site = FakeSource("site", "Some site", [job("Mechanical Engineer", "", "https://a/1", text="Salary $120,000 a year.")], own=False)
        self.assertEqual(self.titles(self.run_search(site)), ["Employer not named: Mechanical Engineer"])

    def test_old_ads_on_job_sites_are_left_out(self):
        pay = {"text": LONG + "\nSalary: $100,000 a year"}
        trabajo = FakeSource("trabajo", "Trabajo", [job("Mechanical Engineer", "Acme", "https://r/1"), job("Mechanical Engineer", "Other", "https://r/2")], own=False,
                             details={"https://r/1": {**pay, "posted": "2026-08-01"}, "https://r/2": {**pay, "posted": "2026-12-01"}})
        own = FakeSource("tulloch", "TULLOCH", [job("Mechanical Engineer", "TULLOCH", "https://o/1", posted="2026-03-01", text=pay["text"])])
        self.assertEqual(self.titles(self.run_search(trabajo, own)), ["Other: Mechanical Engineer", "TULLOCH: Mechanical Engineer"])


class Rules(SearchCase):
    def outcome(self, title, text, **more):
        self.board = self.run_search(FakeSource("own", "Acme", [job(title, "Acme", "https://own/1", text=text, **more)]))
        return next(name for name in ("show", "maybe", "years", "pay", "closed") if self.board[name])

    def test_experience(self):
        pay = "\nSalary: $120,000 a year"
        self.assertEqual(self.outcome("Mechanical Engineer", "Minimum 9 years of experience." + pay), "show")
        self.assertEqual(self.outcome("Mechanical Engineer", "Minimum 10 years of experience." + pay), "years")
        self.assertEqual(self.outcome("Intermediate Mechanical Engineer", "12+ years of experience required." + pay), "years")
        self.assertEqual(self.outcome("Mechanical Engineer", "8-15 years of experience." + pay), "show")
        self.assertEqual(self.outcome("Mechanical Engineer", "10+ years of experience preferred." + pay), "show")
        self.assertEqual(self.outcome("Mechanical Designer", "15 years of experience required." + pay), "show")
        self.assertEqual(self.outcome("Intermediate Mechanical Designer", "15 years of experience required." + pay), "show")

    def test_pay(self):
        self.assertEqual(self.outcome("Mechanical Engineer", "Salary: $90,000 - $120,000"), "show")
        self.assertEqual(self.outcome("Mechanical Engineer", "Salary: $80,000 - $112,000"), "show")
        self.assertEqual(self.outcome("Mechanical Engineer", "Salary: $70,000 - $89,000"), "pay")
        self.assertEqual(self.outcome("Mechanical Designer", "Pay: $20 - $30 per hour"), "pay")
        self.assertEqual(self.outcome("Mechanical Designer", "Pay: $47 - $57 per hour"), "show")

    def test_closing_date_counts_in_sudburys_time(self):
        with mock.patch(f"{__name__}.NOW", datetime(2027, 1, 17, 3, 0, tzinfo=timezone.utc)):  # still the 16th in Sudbury
            found = FakeSource("own", "Acme", [job("Mechanical Engineer", "Acme", "https://own/1", text="Salary: $120,000 a year", closes="2027-01-16")])
            self.assertEqual(len(self.run_search(found, now=NOW)["show"]), 1)
            self.assertEqual(self.run_search(found, now=NOW + timedelta(hours=3))["closed"], 1)


class Guessing(SearchCase):
    def guess(self, title, employer="Acme", **earlier):
        state = {"searched": search.stamp(NOW), "pay": {key: {"last": search.stamp(NOW), **post} for key, post in earlier.items()}}
        result = self.run_search(FakeSource("own", employer, [job(title, employer, "https://own/1", text="A job.")]), state=state)
        return next(((part, job["guess"]) for part in ("show", "maybe") for job in result[part]), None)

    def post(self, employer, level, low, high, kind="engineer"):
        return {"employer": employer, "kind": kind, "level": level, "low": low, "high": high}

    def test_the_employers_own_posts_count_first(self):
        part, guess = self.guess("Senior Mechanical Engineer", a=self.post("acme", "senior", 110_000, 150_000), b=self.post("other", "senior", 90_000, 95_000), c=self.post("acme", "junior", 60_000, 70_000))
        self.assertEqual((part, guess["low"], guess["high"], guess["from"]), ("show", 110_000, 150_000, "1 earlier Acme senior engineer post"))

    def test_then_everyones_at_the_same_level(self):
        part, guess = self.guess("Senior Mechanical Engineer", a=self.post("x", "senior", 100_000, 140_400), b=self.post("y", "senior", 120_000, 160_000), c=self.post("z", "senior", 90_000, 130_000), d=self.post("z", "senior", 50_000, 60_000, "designer"))
        self.assertEqual((part, guess["low"], guess["high"], guess["from"]), ("show", 100_000, 140_000, "3 earlier senior engineer posts"))

    def test_the_same_jobs_earlier_post_is_best(self):
        key = "acme|engineer mechanical"
        part, guess = self.guess("Mechanical Engineer", **{key: self.post("acme", "regular", 95_000, 125_000), "b": self.post("acme", "regular", 60_000, 70_000)})
        self.assertEqual((part, guess["low"], guess["high"]), ("show", 95_000, 125_000))

    def test_a_low_guess_goes_to_the_section_below(self):
        self.assertEqual(self.guess("Mechanical Designer", a=self.post("x", "regular", 60_000, 80_000, "designer"))[0], "maybe")
        self.assertEqual(self.guess("Graduate Mechanical Engineer"), ("maybe", None))
        self.assertEqual(self.guess("Mechanical Engineer"), ("show", None))


class Remembering(SearchCase):
    def setUp(self):
        self.source = FakeSource("jlr", "Acme", [job("Mechanical Engineer", "Acme", "https://own/1")], details={"https://own/1": {"text": "Salary: $120,000 a year"}})
        self.run_search(self.source)

    def test_only_jobs_found_after_the_first_search_are_new(self):
        self.source.ads.append(job("Mechanical Designer", "Acme", "https://own/2", text="Salary: $95,000 a year"))
        later = self.run_search(self.source, state=self.state, now=NOW + timedelta(hours=4))
        self.assertEqual({found["title"]: found["new"] for found in later["show"]}, {"Mechanical Engineer": False, "Mechanical Designer": True})
        later = self.run_search(self.source, state=self.state, now=NOW + timedelta(hours=29))
        self.assertFalse(any(found["new"] for found in later["show"]))

    def test_an_ad_is_read_once_a_day(self):
        for hours in (4, 8, 12):
            self.run_search(self.source, state=self.state, now=NOW + timedelta(hours=hours))
        self.assertEqual(len(self.source.reads), 1)
        self.run_search(self.source, state=self.state, now=NOW + timedelta(hours=24))
        self.assertEqual(len(self.source.reads), 2)

    def test_a_failed_read_keeps_what_was_known(self):
        self.source.details = {"https://own/1": Failed("down")}
        later = self.run_search(self.source, state=self.state, now=NOW + timedelta(hours=24))
        self.assertEqual(later["show"][0]["pay"]["text"], "$120,000 a year")

    def test_a_site_that_is_down_keeps_its_last_list_for_three_days(self):
        other = FakeSource("other", "Other", [])
        self.source.problem = Failed("down")
        later = self.run_search(self.source, other, state=self.state, now=NOW + timedelta(days=2))
        self.assertEqual(len(later["show"]), 1)
        self.assertEqual(self.state["problems"]["jlr"], {"why": "down", "since": search.stamp(NOW + timedelta(days=2))})
        later = self.run_search(self.source, other, state=self.state, now=NOW + timedelta(days=4))
        self.assertEqual(len(later["show"]), 0)
        self.assertEqual(self.state["problems"]["jlr"]["since"], search.stamp(NOW + timedelta(days=2)))
        self.source.problem = None
        self.run_search(self.source, other, state=self.state, now=NOW + timedelta(days=5))
        self.assertEqual(self.state["problems"], {})

    def test_an_ad_a_changing_list_leaves_out_stays_until_its_page_is_gone(self):
        text = {"text": LONG + "\n5 years of experience\nSalary: $120,000 a year"}
        site = FakeSource("talent", "Talent.com", [job("Mechanical Engineer", "Other", "https://t/1")], own=False, keeps=timedelta(days=3), details={"https://t/1": text})
        self.run_search(site)
        site.ads = []
        for hours in (4, 8):
            later = self.run_search(site, state=self.state, now=NOW + timedelta(hours=hours))
            self.assertEqual(self.titles(later), ["Other: Mechanical Engineer"])
        self.assertEqual(len(site.reads), 3)  # checked every time
        site.details = {"https://t/1": Gone("404")}
        self.assertEqual(self.titles(self.run_search(site, state=self.state, now=NOW + timedelta(hours=12))), [])
        site.details = {"https://t/1": text}
        self.assertEqual(self.titles(self.run_search(site, state=self.state, now=NOW + timedelta(hours=16))), ["Other: Mechanical Engineer"])
        self.assertEqual(self.titles(self.run_search(site, state=self.state, now=NOW + timedelta(days=4))), [])

    def test_a_job_disappears_with_its_last_ad(self):
        self.source.details = {"https://own/1": Gone("404")}
        site = FakeSource("trabajo", "Trabajo", [job("Mechanical Engineer", "Acme", "https://r/1")], own=False, details={"https://r/1": {"text": LONG + "\nSalary: $110,000 a year"}})
        shown, = self.run_search(self.source, site, state=self.state, now=NOW + timedelta(hours=24))["show"]
        self.assertEqual([link["url"] for link in shown["links"]], ["https://r/1"])
        self.assertEqual(self.run_search(self.source, state=self.state, now=NOW + timedelta(hours=28))["show"], [])

    def test_when_nothing_can_be_read_the_board_stays(self):
        self.source.problem = Failed("down")
        with self.assertRaises(Failed):
            self.run_search(self.source, state=self.state, now=NOW + timedelta(hours=4))
        self.assertEqual(self.state["searched"], search.stamp(NOW))

    def test_a_reader_that_crashes_is_reported(self):
        self.source.problem = KeyError("Title")
        self.run_search(self.source, FakeSource("other", "Other"), state=self.state)
        self.assertIn("couldn't be read", self.state["problems"]["jlr"]["why"])


class AlertEmails(SearchCase):
    """Emails as alerts.read() gives them. There's no web in these tests, so they'd fail if a page was fetched for one."""

    def setUp(self):
        self.site = FakeSource("site", "Some site", own=False)

    def email(self, *found, site="linkedin", sent=NOW):
        return {"site": site, "sent": sent, "jobs": [{"title": title, "employer": employer, "where": where, "url": url, "pay": None} for title, employer, where, url in found]}

    def test_their_jobs_stay_three_weeks(self):
        mail = [self.email(("Mechanical Engineer", "Acme", "Lively, ON", "https://www.linkedin.com/jobs/view/1/"), ("Mechanical Engineer", "Acme", "Toronto, ON", "https://www.linkedin.com/jobs/view/2/")),
                self.email(("Mechanical Designer", "Acme", "Sudbury, ON", "https://ca.indeed.com/viewjob?jk=1"), site="indeed", sent=NOW - timedelta(hours=9))]
        shown = self.run_search(self.site, mail=mail)["show"]
        self.assertEqual({(job["title"], job["place"], job["links"][0]["name"], job["read"]) for job in shown}, {("Mechanical Engineer", "Lively", "LinkedIn", False), ("Mechanical Designer", "Sudbury", "Indeed", False)})
        mailed = {"linkedin": "2026-12-30T20:00:00+00:00", "indeed": "2026-12-30T11:00:00+00:00"}
        self.assertEqual(self.state["mailed"], mailed)
        self.assertEqual(len(self.run_search(self.site, state=self.state, now=NOW + timedelta(days=21))["show"]), 2)
        self.assertEqual(len(self.run_search(self.site, state=self.state, now=NOW + timedelta(days=21, hours=4))["show"]), 0)
        self.assertEqual(self.state["mailed"], mailed)

    def test_a_job_in_several_emails_is_listed_once(self):
        paid, plain = "https://ca.indeed.com/jobs?q=Mechanical+Engineer+Acme", "https://ca.indeed.com/viewjob?jk=1"
        shown, = self.run_search(self.site, mail=[self.email(("Mechanical Engineer", "Acme", "Sudbury, ON", url), site="indeed") for url in (paid, plain, paid)])["show"]
        self.assertEqual([found["url"] for found in self.state["lists"]["indeed"]["ads"]], [paid, plain])
        self.assertEqual([link["url"] for link in shown["links"]], [plain])

    def test_a_job_on_another_site_gets_one_more_link(self):
        self.site.id, self.site.ads = "talent", [job("Mechanical Engineer", "Acme Ltd.", "https://a.example/1")]
        shown, = self.run_search(self.site, mail=[self.email(("Mechanical Engineer", "Acme", "Sudbury, ON", "https://www.linkedin.com/jobs/view/1/"))])["show"]
        self.assertEqual([link["url"] for link in shown["links"]], ["https://a.example/1", "https://www.linkedin.com/jobs/view/1/"])

    def test_a_job_that_left_the_employers_own_list_is_closed(self):
        mail = [self.email(("Mechanical Engineer", "Vale Base Metals", "Sudbury, ON", "https://www.linkedin.com/jobs/view/1/"))]
        self.assertEqual(self.titles(self.run_search(FakeSource("vale", "Vale"), mail=mail)), [])

    def test_every_job_that_is_not_on_the_board_is_listed_with_the_reason(self):
        link = "https://www.linkedin.com/jobs/view/{}/".format
        email = self.email(("Mechanical Engineer", "Acme", "Lively, ON", link(1)), ("Process Engineer", "Acme", "Lively, ON", link(2)), ("Mechanical Engineer", "Acme", "Toronto, ON", link(3)),
                           ("Nurse", "Clinic", "Toronto, ON", link(4)), ("Mechanical Engineer", "Vale", "Sudbury, ON", link(5)), ("Mechanical Designer", "Cheap Co", "Sudbury, ON", link(6)),
                           ("Graduate Mechanical Engineer", "Acme", "Sudbury, ON", link(8)), ("", "", "", link(7)), ("Chief Mechanical Engineer", "Old Co", "Sudbury, ON", link(10)),
                           ("Lead Mechanical Engineer", "Late Co", "Sudbury, ON", link(11)))
        self.site.ads = [job("Chief Mechanical Engineer", "Old Co", "https://a.example/1", text=LONG + "12 years of experience required. Salary: $150,000 a year"),
                         job("Lead Mechanical Engineer", "Late Co", "https://a.example/2", text=LONG + "Salary: $150,000 a year", closes="2026-12-01")]
        email["jobs"][5]["pay"] = {"low": 50_000, "high": 60_000, "unit": "year", "text": "$50,000–$60,000 a year"}
        board = self.run_search(self.site, FakeSource("vale", "Vale"), mail=[email])
        self.assertEqual((self.titles(board), self.titles(board, "maybe")), (["Acme: Mechanical Engineer"], ["Acme: Graduate Mechanical Engineer"]))
        self.assertEqual({job["url"]: job["why"] for job in board["skipped"]}, {link(2): "title", link(3): "place", link(4): "both", link(5): "own", link(6): "pay", link(7): "unread", link(10): "years", link(11): "closed"})
        self.assertLessEqual({job["why"] for job in board["skipped"]}, set(page.WHY))
        self.assertIn({"title": "Process Engineer", "employer": "Acme", "where": "Lively, ON", "url": link(2), "why": "title"}, board["skipped"])
        self.site.ads = []
        later = self.run_search(self.site, state=self.state, now=NOW + timedelta(days=3), mail=[self.email(("Nurse", "Clinic", "Toronto, ON", link(4)), ("Cook", "Diner", "Sudbury, ON", link(9)))])["skipped"]
        self.assertEqual({job["url"] for job in later[:2]}, {link(4), link(9)})  # the newest first, and each job once
        self.assertEqual({job["url"] for job in later[2:]}, {link(number) for number in (2, 3, 6, 7)})  # the others' own ads are gone, so nothing rules out their jobs any more
        self.assertEqual({job["url"] for job in self.run_search(self.site, state=self.state, now=NOW + timedelta(days=8))["skipped"]}, {link(4), link(9)})
        self.assertEqual(self.run_search(self.site, state=self.state, now=NOW + timedelta(days=11))["skipped"], [])

    def test_a_skipped_job_that_several_emails_have_is_listed_once(self):
        link = "https://www.linkedin.com/jobs/view/{}/".format
        mail = [self.email(("Process Engineer", "Acme", "Greater Sudbury, Ontario, Canada", link(1)), ("Mechanical Engineer", "Acme", "Toronto, Ontario, Canada", link(2)), ("Process Engineer", "Acme Inc.", "Lively, ON", link(3)), ("", "", "", link(4)), ("", "", "", link(5))),
                self.email(("Process Engineer", "Acme", "Sudbury, ON", "https://ca.indeed.com/viewjob?jk=1"), ("Mechanical Engineer", "Acme", "Toronto, ON", "https://ca.indeed.com/viewjob?jk=2"), ("Mechanical Engineer", "Acme", "Ottawa, ON", "https://ca.indeed.com/viewjob?jk=3"), site="indeed")]
        found = self.run_search(self.site, mail=mail)["skipped"]
        self.assertEqual(sorted((job["title"], job["where"].split(",")[0].removeprefix("Greater ")) for job in found), [("", ""), ("", ""), ("Mechanical Engineer", "Ottawa"), ("Mechanical Engineer", "Toronto"), ("Process Engineer", "Sudbury")])

    def test_a_skipped_job_goes_on_the_board_once_the_rules_allow_it(self):
        self.run_search(self.site, mail=[self.email(("Rotating Equipment Engineer", "Acme", "Sudbury, ON", "https://www.linkedin.com/jobs/view/1/"))])
        with mock.patch("jobboard.rules.section", return_value=1):
            board = self.run_search(self.site, state=self.state, now=NOW + timedelta(days=2))
        self.assertEqual((self.titles(board), board["skipped"]), (["Acme: Rotating Equipment Engineer"], []))

    def test_an_email_that_cannot_be_read_is_reported(self):
        self.run_search(self.site, mail=[self.email(site="indeed"), {"site": "linkedin", "sent": NOW, "jobs": None}])
        self.assertEqual(list(self.state["problems"]), ["linkedin"])
        self.run_search(self.site, state=self.state)
        self.assertEqual(self.state["problems"], {})


class Names(unittest.TestCase):
    def test_employers(self):
        for names in (("WSP", "WSP Canada Inc.", "WSP in Canada", "WSP Global Inc."), ("CIMA+", "CIMA Canada Inc", "Cima +"), ("Fluor", "Fluor Corporation", "TRS Staffing Solutions"),
                      ("AtkinsRéalis", "Atkins Realis", "SNC-Lavalin"), ("J.L. Richards", "J.L. Richards & Associates Limited", "JL Richards"), ("Glencore", "Glencore Canada Corporation, Copper"),
                      ("Bestech", "Bestech-9", "BESTECH"), ("Acme Ltd.", "Acme Inc", "ACME")):
            self.assertEqual(len({search.employer(name)[0] for name in names}), 1, names)
        self.assertNotEqual(search.employer("Experis")[0], search.employer("EXP")[0])

    def test_titles(self):
        same = search.title_words("Senior Mechanical Engineer - Mines and Ports (Sudbury)")
        self.assertEqual(search.title_words("Sr. Mechanical Engineer, Mines & Ports"), same)
        self.assertNotEqual(search.title_words("Senior Mechanical Engineer"), same)


if __name__ == "__main__":
    unittest.main()
