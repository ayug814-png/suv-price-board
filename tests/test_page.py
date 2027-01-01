"""The board page, and the once-per-4-hours rule."""
import re
import unittest
from datetime import datetime, timezone
from pathlib import Path

import jobs
from jobboard import page, rules

NOW = datetime(2026, 12, 30, 20, 0, tzinfo=timezone.utc)  # 3 p.m. in Sudbury


def job(**more):
    return {"key": "acme|engineer", "section": 1, "title": "Mechanical Engineer", "employer": "Acme", "place": "Lively", "also": [], "experience": rules.experience("5+ years of experience"),
            "read": True, "pay": rules.pay("Salary: $95,000 - $120,000"), "guess": None, "level": "regular", "terms": "", "posted": "2026-12-24", "closes": "", "new": False,
            "links": [{"name": "Acme", "url": "https://acme.example/1"}], **more}


def draw(*show, maybe=(), skipped=(), problems=None, lists=None, mailed=None, **counts):
    state = {"searched": "2026-12-30T20:00:00+00:00", "problems": problems or {}, "lists": lists or {}, "mailed": mailed or {}, "board": {"show": list(show), "maybe": list(maybe), "skipped": list(skipped), "years": 0, "pay": 0, "closed": 0, **counts}}
    return page.render(state, NOW)


def text(markup):
    """What the page says, with plain dashes and quotes."""
    return " ".join(rules.text_of(markup).split())


class Page(unittest.TestCase):
    def test_a_job_shows_everything_that_was_asked_for(self):
        shown = draw(job(also=["Timmins"], closes="2027-01-16", terms="Contract", new=True, links=[{"name": "Acme", "url": "https://acme.example/1?a=1&b=2"}, {"name": "Indeed", "url": "https://indeed.example/2"}]))
        self.assertIn('<h3><a href="https://acme.example/1?a=1&amp;b=2" target="_blank" rel="noopener noreferrer">Mechanical Engineer</a></h3>', shown)
        for part in ("Acme New Contract", "Experience 5+ years", "Pay $95,000-$120,000 a year", "Location Lively or Timmins", "Posted Dec 24", "Closes Jan 16, 2027", "Also on Indeed", "1 job , 1 new", "Dec 30 at 3 p.m., next one around 7 p.m."):
            self.assertIn(part, text(shown))
        self.assertNotIn("Starts below", shown)

    def test_pay(self):
        self.assertIn("Starts below $90,000", draw(job(pay=rules.pay("Salary: $80,000 - $112,000"))))
        self.assertIn("$47-$57 an hour about $98,000-$119,000 a year", text(draw(job(pay=rules.pay("$47 - $57 per hour", shown_as_pay=True)))))
        guessed = text(draw(job(pay=None, guess={"low": 95000, "high": 125000, "from": "3 earlier engineer posts"})))
        self.assertIn("Estimate: $95,000-$125,000 a year, from 3 earlier engineer posts", guessed)
        self.assertIn("Not posted and no earlier post to go by", text(draw(job(pay=None))))

    def test_experience_that_is_not_known(self):
        self.assertIn("Experience Not stated", text(draw(job(experience=None))))
        self.assertIn("Experience See the ad", text(draw(job(experience=None, read=False))))

    def test_many_towns_are_shortened(self):
        self.assertIn("Lively or A, B, C, 2 more", text(draw(job(also=["A", "B", "C", "D", "E"]))))

    def test_sections(self):
        shown = text(draw(job(), job(section=3, title="Mechanical Designer"), maybe=[job(section=3, title="Junior Mechanical Designer", pay=None)], years=2, pay=1))
        self.assertRegex(shown, r"1 Mechanical Engineer 1 .* 2 Intermediate Mechanical Engineer 0 .* 3 Mechanical Designer 1 .* 4 Intermediate Mechanical Designer 0 .* Probably under \$90,000 1 ")
        self.assertIn("Left out: 2 ask for 10 or more years of experience, 1 pays less than $90,000.", shown)

    def test_text_from_ads_cannot_become_markup(self):
        shown = draw(job(title="<script>alert(1)</script>", employer='"><img src=x>', also=["<b>x</b>"], links=[{"name": "<i>", "url": "javascript:alert(1)"}, {"name": "x", "url": 'https://x.example/"onclick="a'}]))
        for bad in ("<script>alert", "<img", "<b>x", "javascript:", '"onclick'):
            self.assertNotIn(bad, shown)

    def test_sites_that_could_not_be_read(self):
        shown = text(draw(job(), problems={"talent": {"why": "talent.com turns robots away (HTTP 403)", "since": "2026-12-29T16:00:00+00:00"}}, lists={"talent": {"at": "2026-12-29T12:00:00+00:00", "ads": []}}))
        self.assertIn("Couldn't read Talent.com this time.", shown)
        self.assertIn("Talent.com : couldn't be read since Dec 29 at 11 a.m. (talent.com turns robots away (HTTP 403)); last read Dec 29 at 7 a.m.", shown)

    def test_alert_emails(self):
        before = text(draw(job()))
        self.assertIn("Jobs from their alert emails show above once those are set up.", before)
        self.assertNotIn("LinkedIn alert emails", before)
        after = text(draw(job(), mailed={"linkedin": "2026-12-30T04:30:00+00:00"}, lists={"linkedin": {"at": "2026-12-30T20:00:00+00:00", "ads": [{}, {}]}}))
        self.assertIn("Jobs from their alert emails show above. Last email: LinkedIn on Dec 29.", after)
        self.assertIn("LinkedIn alert emails : 2 matching ads", after)
        self.assertNotIn("Indeed alert emails", after)
        problem = text(draw(job(), mailed={"linkedin": "2026-12-30T04:30:00+00:00"}, problems={"linkedin": {"why": "a new layout", "since": "2026-12-30T20:00:00+00:00"}}))
        self.assertIn("LinkedIn alert emails : some couldn't be read (a new layout)", problem)

    def test_jobs_skipped_from_alert_emails(self):
        self.assertNotIn("Skipped from alert emails", draw(job()))
        skipped = [{"title": "<b>Nurse", "employer": "Clinic & Co", "where": "Toronto, ON", "url": "https://l.example/1", "why": "both"}, {"title": "", "employer": "", "where": "", "url": "https://l.example/2", "why": "unread"},
                   {"title": "Process Engineer", "employer": "Acme", "where": "Lively, Ontario, Canada", "url": "https://l.example/3", "why": "title"}]
        shown = draw(job(), skipped=skipped)
        self.assertRegex(text(shown), r"Skipped from alert emails 3 .* 7 days .* Open this job Couldn't be read from the email Process Engineer Acme · Lively, Ontario Another kind of job Nurse Clinic & Co · Toronto, ON Another kind of job, and not in the Sudbury area")
        self.assertIn('<a href="https://l.example/3" target="_blank" rel="noopener noreferrer">Process Engineer</a>', shown)
        self.assertNotIn("<b>Nurse", shown)

    def test_the_worker_can_add_its_parts(self):
        shown = draw(job())
        self.assertEqual((shown.count("<body>"), shown.count("<!--latest email-->"), shown.count("</body>")), (1, 1, 1))
        worker = (Path(__file__).parent.parent / "site" / "worker.js").read_text(encoding="utf-8")
        self.assertIn('.replace("<!--latest email-->"', worker)
        self.assertEqual(len(re.findall(r"<(?:script|link|img)[^>]*(?:src|href)=", shown)), 0)  # nothing is loaded from elsewhere


class Slots(unittest.TestCase):
    def test_one_search_per_four_hours(self):
        def slot(hour, minute=0):
            return jobs.slot(datetime(2026, 12, 30, hour, minute, tzinfo=timezone.utc))
        self.assertEqual(slot(0), slot(3, 59))
        self.assertEqual(slot(20), slot(23, 59))
        self.assertNotEqual(slot(3, 59), slot(4))


if __name__ == "__main__":
    unittest.main()
