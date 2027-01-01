"""Reading Indeed's and LinkedIn's job alert emails. These ones are made up, in the layout of real ones."""
import re
import unittest
from email.message import EmailMessage
from pathlib import Path

from jobboard import alerts
from jobboard.sources import ad

INDEED = """\
Indeed Job Alert

2 new mechanical engineer jobs in Sudbury, ON

These job ads match your saved job alert
Jobs 1-2 of 2 new jobs
See matching results on Indeed: https://ca.indeed.com/jobs?q=mechanical+engineer&l=Sudbury%2C+ON&alid=PERSONAL


Mechanical Engineer
Northern Pumps Ltd. - Sudbury, ON
$95,000 – $115,000 a year
Easily apply
Design pump stations for mines. 5+ years of experience.
1 day ago
https://ca.indeed.com/rc/clk/dl?jk=0123456789abcdef&from=ja&qd=PERSONAL&tk=PERSONAL

Mechanical Designer - Conveyors
Nickel Works - North - Lively, ON
Estimated: $80K - $100K a year
Just posted
https://ca.indeed.com/pagead/clk/dl?mo=r&ad=PERSONAL

You can edit this job alert here: https://ca.indeed.com/alerts/edit?alid=PERSONAL
"""
INDEED_PAGE = """
<html><head><title>2 new jobs</title><style>a { color: blue }</style></head><body><h1>2 new mechanical engineer jobs</h1>
<table><tr><td><h2><a href="https://ca.indeed.com/rc/clk/dl?jk=0123456789abcdef&amp;qd=PERSONAL"><b>Mechanical</b> Engineer</a></h2></td></tr>
<tr><td>Northern Pumps - Mining</td><td>3.9</td></tr><tr><td>Sudbury, ON P3E 5P4</td></tr>
<tr><td>$95,000 - $115,000 a year</td></tr><tr><td>Design pump stations.</td></tr><tr><td>30+ days ago</td></tr></table>
<table><tr><td><a href="https://engage.indeed.com/f/a/PERSONAL">Mechanical Designer - Conveyors</a></td></tr><tr><td>Nickel Works - North - Lively, ON</td></tr><tr><td>Hier</td></tr></table>
<a href="https://ca.indeed.com/alerts/edit?alid=PERSONAL">Edit this alert</a><p>Indeed Ireland Operations</p></body></html>"""
LINKEDIN = """\
Your job alert for mechanical engineer in Greater Sudbury, Ontario, Canada
New jobs match your preferences.
Mechanical Engineer, Mining
Northern Pumps Ltd.
Greater Sudbury, Ontario, Canada
This company is actively hiring
View job: https://www.linkedin.com/comm/jobs/view/4100000001/?trackingId=PERSONAL&otpToken=PERSONAL

---------------------------------------------------------

Mechanical Designer
Nickel Works
Lively, ON
View job: https://www.linkedin.com/comm/jobs/view/4100000002/?trackingId=PERSONAL

---------------------------------------------------------
See all jobs on LinkedIn:  https://www.linkedin.com/comm/jobs/search?keywords=PERSONAL
"""
LINKEDIN_PAGE = """
<html><body><h2>Your job alert for mechanical engineer</h2>
<table><tr><td><a href="https://www.linkedin.com/comm/jobs/view/4100000001/?trk=PERSONAL-logo"><img alt="logo"></a></td>
<td><a href="https://www.linkedin.com/comm/jobs/view/4100000001/?trk=PERSONAL-card"><table>
<tr><td><a href="https://www.linkedin.com/comm/jobs/view/4100000001/?trk=PERSONAL-title">Mechanical Engineer, Mining</a></td></tr>
<tr><td><p>Northern Pumps Ltd. &middot; Greater Sudbury, Ontario, Canada (On-site)</p></td></tr><tr><td><p>CA$95K-CA$115K / year</p></td></tr>
</table></a></td></tr></table><p>Actively recruiting</p>
<table><tr><td><a href="https://www.linkedin.com/comm/jobs/view/mechanical-designer-at-nickel-works-4100000002?trk=PERSONAL">Mechanical Designer</a>
<p>Nickel Works &middot; Lively, ON (Hybrid)</p></td></tr></table><a href="https://www.linkedin.com/comm/jobs/search?PERSONAL">See all jobs</a></body></html>"""


def email(sender, text="", page="", date="Wed, 30 Dec 2026 02:00:00 +0000"):
    message = EmailMessage()
    message["From"], message["Subject"] = sender, "New jobs"
    if date:
        message["Date"] = date
    if text:
        message.set_content(text)
    if page and text:
        message.add_alternative(page, subtype="html")
    elif page:
        message.set_content(page, subtype="html")
    return message.as_bytes()


FROM_INDEED, FROM_LINKEDIN = "Indeed <donotreply@jobalert.indeed.com>", "LinkedIn Job Alerts <jobalerts-noreply@linkedin.com>"


def summary(raw):
    return [(job["title"], job["employer"], job["where"], (job.get("pay") or {}).get("text"), job.get("posted"), job["url"]) for job in alerts.read(raw)["jobs"]]


class Indeed(unittest.TestCase):
    def test_the_plain_half(self):
        self.assertEqual(summary(email(FROM_INDEED, INDEED, INDEED_PAGE)), [  # the email came on the 29th at 9 p.m. in Sudbury
            ("Mechanical Engineer", "Northern Pumps Ltd.", "Sudbury, ON", "$95,000–$115,000 a year", "2026-12-28", "https://ca.indeed.com/viewjob?jk=0123456789abcdef"),
            ("Mechanical Designer - Conveyors", "Nickel Works - North", "Lively, ON", None, "2026-12-29", "https://ca.indeed.com/jobs?q=Mechanical+Designer+-+Conveyors+Nickel+Works+-+North&l=Lively%2C+ON")])

    def test_the_html_half_alone(self):
        self.assertEqual(summary(email(FROM_INDEED, page=INDEED_PAGE)), [
            ("Mechanical Engineer", "Northern Pumps - Mining", "Sudbury, ON P3E 5P4", "$95,000–$115,000 a year", "2026-11-29", "https://ca.indeed.com/viewjob?jk=0123456789abcdef"),
            ("Mechanical Designer - Conveyors", "Nickel Works - North", "Lively, ON", None, "2026-12-28", "https://ca.indeed.com/jobs?q=Mechanical+Designer+-+Conveyors+Nickel+Works+-+North&l=Lively%2C+ON")])

    def test_a_job_in_only_one_half(self):
        paid = '<p><a href="https://ca.indeed.com/pagead/clk/dl?ad=PERSONAL">Senior Mechanical Designer</a></p><p>Acme</p><p>Sudbury, ON</p><a href="https://ca.indeed.com/alerts/edit'
        both = summary(email(FROM_INDEED, INDEED, INDEED_PAGE.replace('<a href="https://ca.indeed.com/alerts/edit', paid)))
        self.assertEqual([job[:3] for job in both], [("Mechanical Engineer", "Northern Pumps Ltd.", "Sudbury, ON"), ("Mechanical Designer - Conveyors", "Nickel Works - North", "Lively, ON"), ("Senior Mechanical Designer", "Acme", "Sudbury, ON")])

    def test_its_own_guess_at_the_pay_does_not_count(self):
        first, second = alerts.read(email(FROM_INDEED, INDEED))["jobs"]
        self.assertIn("5+ years", first["excerpt"])
        self.assertNotIn("$", second["excerpt"])


class LinkedIn(unittest.TestCase):
    engineer = ("Mechanical Engineer, Mining", "Northern Pumps Ltd.", "Greater Sudbury, Ontario, Canada", "$95,000–$115,000 a year", None, "https://www.linkedin.com/jobs/view/4100000001/")
    designer = ("Mechanical Designer", "Nickel Works", "Lively, ON", None, None, "https://www.linkedin.com/jobs/view/4100000002/")

    def test_both_halves(self):
        self.assertEqual(summary(email(FROM_LINKEDIN, LINKEDIN, LINKEDIN_PAGE)), [self.engineer, self.designer])

    def test_either_half_alone(self):
        self.assertEqual(summary(email(FROM_LINKEDIN, page=LINKEDIN_PAGE)), [self.engineer, self.designer])
        self.assertEqual(summary(email(FROM_LINKEDIN, LINKEDIN)), [(*self.engineer[:3], None, *self.engineer[4:]), self.designer])


class AnyEmail(unittest.TestCase):
    def test_personal_links_are_never_kept(self):
        for raw in (email(FROM_INDEED, INDEED), email(FROM_INDEED, page=INDEED_PAGE), email(FROM_LINKEDIN, LINKEDIN, LINKEDIN_PAGE)):
            self.assertNotIn("PERSONAL", repr(alerts.read(raw)))

    def test_every_job_in_these_fits_the_search(self):
        for raw in (email(FROM_INDEED, INDEED), email(FROM_INDEED, page=INDEED_PAGE), email(FROM_LINKEDIN, LINKEDIN, LINKEDIN_PAGE)):
            self.assertTrue(all(ad(**job) for job in alerts.read(raw)["jobs"]))

    def test_other_mail_is_not_an_alert(self):
        self.assertIsNotNone(alerts.read(email(FROM_LINKEDIN, LINKEDIN).replace(b"Alerts <jobalerts-", b"Alerts\n <jobalerts-")))  # a header can go on to the next line
        for sender in ("Indeed <donotreply@match.indeed.com>", '"jobalerts-noreply@linkedin.com" <x@evil.example>', "jobalerts-noreply@linkedin.com.evil.example", ""):
            self.assertIsNone(alerts.read(email(sender, LINKEDIN)))
        self.assertIsNone(alerts.read(b""))

    def test_a_new_layout_is_noticed(self):
        for unknown in ("Job https://www.linkedin.com/comm/jobs/view/4100000001/", "3 new mechanical engineer jobs in Sudbury, ON", "1 nouvel emploi"):
            self.assertIsNone(alerts.read(email(FROM_LINKEDIN, unknown))["jobs"])
        for none in ("Your job alert was created. We'll email you new jobs.", "0 new jobs for mechanical engineer"):
            self.assertEqual(alerts.read(email(FROM_LINKEDIN, none))["jobs"], [])

    def test_a_job_that_cannot_be_read_is_still_listed(self):
        for sender, text, lost, url in ((FROM_LINKEDIN, LINKEDIN, "Nickel Works\nLively, ON\n", "https://www.linkedin.com/jobs/view/4100000002/"),
                                        (FROM_INDEED, INDEED + "\nhttps://ca.indeed.com/rc/clk/dl?jk=fedcba9876543210&qd=PERSONAL\n", "", "https://ca.indeed.com/viewjob?jk=fedcba9876543210")):
            *read, unread = alerts.read(email(sender, text.replace(lost, "")))["jobs"]
            self.assertEqual(unread, {"title": "", "employer": "", "where": "", "url": url})
            self.assertTrue(read and all(ad(**job) for job in read))

    def test_odd_emails_do_not_stop_the_search(self):
        raw = email(FROM_LINKEDIN, LINKEDIN)
        self.assertEqual(len(alerts.read(raw.replace(b'charset="utf-8"', b'charset="made-up"'))["jobs"]), 2)
        for date in ("", "not a date", "Wed, 30 Dec 2026 02:00:00 -0000"):
            self.assertIsNotNone(alerts.read(email(FROM_LINKEDIN, LINKEDIN).replace(b"Wed, 30 Dec 2026 02:00:00 +0000", date.encode()))["sent"].tzinfo)

    def test_the_website_takes_in_mail_from_the_same_senders(self):
        worker = (Path(__file__).parent.parent / "site" / "worker.js").read_text(encoding="utf-8")
        listed = re.search(r"const ALERT_SENDERS = \[(.*?)\]", worker)[1]
        self.assertEqual(set(re.findall(r'"([^"]+)"', listed)), set(alerts.SENDERS))


if __name__ == "__main__":
    unittest.main()
