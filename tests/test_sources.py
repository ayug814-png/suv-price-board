"""Each source's reader, checked against small copies of the site's layout with made-up jobs."""
import json
import unittest

from jobboard import sources
from jobboard.sources import Unreadable
from jobboard.web import Gone


class FakeWeb:
    """Answers with the first canned page whose key is in the address."""

    def __init__(self, pages):
        self.pages, self.asked = pages, []

    def text(self, url, **options):
        self.asked.append(url)
        for part, page in self.pages.items():
            if part in url:
                if isinstance(page, Exception):
                    raise page
                return page
        return "<html></html>"

    def json(self, url, headers=None, **options):
        page = self.text(url)
        return page if isinstance(page, (dict, list)) else json.loads(page)


def source(id):
    return next(source for source in sources.SOURCES if source.id == id)


def posting(**more):
    data = {"@context": "https://schema.org/", "@type": "JobPosting", "title": "Mechanical Engineer", "datePosted": "2026-12-18",
            "description": "<p>5+ years of experience in mining.</p>", **more}
    return f'<html><script type="application/ld+json">{json.dumps(data)}</script></html>'


class JobSites(unittest.TestCase):
    def test_jobs_in_the_north(self):
        card = ('<article data-target="job-post-list-item" post_id="1" data-test-duration="permanent" data-test-region="Val Caron" class="x">'
                '<h2><a class="wfwe-list-item-posting-link job-posting-link" target="_blank" href="https://en.agilus.ca/jobs/jobdetails.aspx?jobId=1&amp;x=2" '
                'data-job-title="Mechanical Designer &#8211; Mining" data-employer="Smith &amp; Sons" data-nocs-2021="21301">Mechanical Designer</a></h2>'
                '<p class="wdt-job-posting-list-item-excerpt"><span>2026-12-25 · </span><span>Job posted on 2026-12-25 in Val Caron</span>'
                '<span class="sr">Short Description: Pay: $20.00-$30.00 per…</span></p></article>')
        other = card.replace("Mechanical Designer &#8211; Mining", "Heavy Equipment Mechanic")
        web = FakeWeb({"jobsinthenorth": f"<main>{card}{other}</main>"})
        found, = source("jobsinthenorth").search(web)
        self.assertEqual({key: found[key] for key in ("title", "employer", "place", "posted", "url")}, {
            "title": "Mechanical Designer - Mining", "employer": "Smith & Sons", "place": "Val Caron", "posted": "2026-12-25",
            "url": "https://en.agilus.ca/jobs/jobdetails.aspx?jobId=1&x=2"})
        self.assertEqual(found["excerpt"], "Pay: $20.00-$30.00 per…")

    def test_original_ads_are_read_only_where_robots_are_welcome(self):
        web = FakeWeb({"agilus": "<p>5 - 10 years of experience</p><p>6 - 12 month contract</p>", "example.org": posting()})
        read = source("jobsinthenorth").read
        self.assertEqual(read(web, {"url": "https://ca.indeed.com/viewjob?jk=1"}), {})
        self.assertEqual(read(web, {"url": "https://www.careerbeacon.com/en/job/1"}), {})
        self.assertEqual(web.asked, [])
        self.assertEqual(read(web, {"url": "https://en.agilus.ca/jobs/1"})["terms"], "Contract")
        self.assertEqual(read(web, {"url": "https://jobs.example.org/1"})["text"], "5+ years of experience in mining.")

    def test_talent(self):
        card = ('<article class="JobCard_card__TSiPB"><h2 class="JobCard_title__X32Qk">Senior Mechanical Engineer</h2><address><span class="JobCard_company__NmRol">BESTECH</span>'
                '<span class="JobCard_bullet__IlWM8">•</span><span class="JobCard_location__nmTtw">Sudbury, ON, Canada</span></address><div class="JobCard_body__Q46Ym">'
                '<div class="style_tagsJob__3jXPg"><span class="a">CA$124,000.00–CA$159,000.00 yearly</span><span>Permanent, Full-time</span></div>'
                '<p class="JobCard_snippet__rqX60">An engineering firm ...<!-- --> <a href="/view?id=643462120042791069">Show more</a></p></div>'
                '<time class="JobCard_timeText__wyyGm" dateTime="2026-10-28T01:06:02Z">30+ days ago</time></article>')
        web = FakeWeb({"espanola": "<html></html>", "ca.talent.com/jobs": card})
        found, = source("talent").search(web)
        self.assertEqual((found["title"], found["employer"], found["place"], found["posted"], found["url"], found["pay"]["text"]),
                         ("Senior Mechanical Engineer", "BESTECH", "Sudbury", "2026-10-28", "https://ca.talent.com/view?id=643462120042791069", "$124,000–$159,000 a year"))
        with self.assertRaises(Unreadable):
            source("talent").search(FakeWeb({}))

    def test_talent_reads_ads_with_and_without_data(self):
        salary = {"@type": "MonetaryAmount", "currency": "CAD", "value": {"@type": "QuantitativeValue", "minValue": 90000, "maxValue": 130000, "unitText": "YEAR"}}
        read = source("talent").read
        details = read(FakeWeb({"view": posting(baseSalary=salary)}), {"url": "https://ca.talent.com/view?id=1"})
        self.assertEqual((details["pay"]["text"], details["posted"], details["text"]), ("$90,000–$130,000 a year", "2026-12-18", "5+ years of experience in mining."))
        plain = "<div>Similar</div><span>Job description</span><p>Minimum 10 years of experience.</p><h2>Create a job alert for this search</h2><p>20 years of experience</p>"
        self.assertEqual(read(FakeWeb({"view": plain}), {"url": "https://ca.talent.com/view?id=1"})["text"].strip(), "Job description\nMinimum 10 years of experience.")

    def test_trabajo(self):
        card = ('<li class="nf-job list-group-item" data-url="https://ca.trabajo.org/job-5018-46c8" title="x"><h3 class="serp-row-title"><a href="#">Mechanical Engineer – Mining</a></h3>'
                '<a href="/company/x" class="to-company-link">J.L. Richards &amp; Associates</a><span class="serp-meta-location">Greater Sudbury</span>'
                '<span class="to-badge to-badge--new">New</span><span class="to-badge to-badge--salary">$87,000 - $120,000/year</span><p class="serp-excerpt">A role</p></li>')
        found, = source("trabajo").search(FakeWeb({"trabajo": card}))
        self.assertEqual((found["title"], found["employer"], found["place"], found["pay"]["text"]), ("Mechanical Engineer - Mining", "J.L. Richards & Associates", "Greater Sudbury", "$87,000–$120,000 a year"))

    def test_job_bank(self):
        def card(number, title, where):
            return (f'<article id="article-{number}" class="action-buttons"><a href="/jobsearch/jobposting/{number};jsessionid=90CE.jobsearch75?source=searchresults" class="resultJobItem"><h3 class="title">'
                    f'<span class="flag"><span class="distance">1 - 3 km</span></span> <span class="noctitle"> {title} </span> </h3><ul class="list-unstyled"><li class="date">December 18, 2026 </li>'
                    f'<li class="business">Acme</li><li class="location"><span class="fas" aria-hidden="true"></span> <span class="wb-inv">Location</span> {where} </li>'
                    f'<li class="salary"><span class="fa fa-dollar" aria-hidden="true"></span> Salary $45.00 to $60.00 hourly</li></ul></a></article>')
        page = '<span class="found" id="results-count">3</span>' + card(51, "mechanical engineer", "Lively (ON)") + card(52, "welder", "Lively (ON)") + card(53, "mechanical engineer", "North Bay (ON)")
        found, = source("jobbank").search(FakeWeb({"searchstring=mechanical+engineer": page, "searchstring": '<span id="results-count">0</span>'}))
        self.assertEqual((found["title"], found["employer"], found["place"], found["posted"], found["pay"]["text"], found["url"]),
                         ("Mechanical Engineer", "Acme", "Lively", "2026-12-18", "$45–$60 an hour", "https://www.jobbank.gc.ca/jobsearch/jobposting/51"))
        with self.assertRaises(Unreadable):
            source("jobbank").search(FakeWeb({}))


class Employers(unittest.TestCase):
    def test_oracle(self):
        jobs = [{"Id": "1", "Title": "Mechanical Designer, Mining", "PostedDate": "2026-12-24", "PrimaryLocation": "St. John's, NL, Canada", "secondaryLocations": [{"Name": "Sudbury, ON, Canada"}, {"Name": "North Bay, ON, Canada"}]},
                {"Id": "2", "Title": "Intermediate Mechanical Engineer", "PostedDate": "2026-12-24", "PrimaryLocation": "Saskatoon, SK, Canada", "secondaryLocations": []}]
        towns = [{"Id": 1, "Name": "ON, Canada"}, {"Id": 7, "Name": "Sudbury, ON, Canada"}]
        web = FakeWeb({"keyword=sudbury": {"items": [{"locationsFacet": towns}]}, "selectedLocationsFacet=7,": {"items": [{"requisitionList": jobs}]}, "RequisitionDetails": {"items": [{"ExternalDescriptionStr": "<p>MB &amp; ON: $72,400 - $99,700</p>"}]}})
        found, = source("exp").search(web)
        self.assertEqual((found["place"], found["also"], found["ref"]), ("Sudbury", ["St. John's", "North Bay"], "1"))
        self.assertTrue(found["url"].endswith("/sites/CX/job/1"))
        self.assertEqual(source("exp").read(web, found)["text"], "MB & ON: $72,400 - $99,700")
        self.assertEqual(source("exp").search(FakeWeb({"keyword=sudbury": {"items": [{"locationsFacet": towns[:1]}]}})), [])  # no jobs in Sudbury
        with self.assertRaises(Unreadable):
            source("exp").search(FakeWeb({"recruiting": {"items": []}}))

    def test_successfactors(self):
        row = ('<tr class="data-row"><td><span class="jobTitle"><a href="/job/Sudbury-Mechanical-Designer-ON/1/" class="jobTitle-link">Mechanical Designer</a></span></td>'
               '<td><span class="jobLocation"> Sudbury, ON, CA </span></td><td><span class="jobDate">Dec 24, 2026 </span></td></tr>')
        web = FakeWeb({"/search/": f'<input id="keywordsearch-q">{row}', "/job/": '<span itemprop="description" class="jobdescription"><p>4 years of experience</p></span><div class="social-apply-button-container">Apply</div>'})
        found, = source("hatch").search(web)
        self.assertEqual((found["title"], found["place"], found["posted"], found["url"]), ("Mechanical Designer", "Sudbury", "2026-12-24", "https://jobs.hatch.com/job/Sudbury-Mechanical-Designer-ON/1/"))
        self.assertEqual(source("hatch").read(web, found)["text"], "4 years of experience")
        with self.assertRaises(Unreadable):
            source("hatch").search(FakeWeb({}))

    def test_eightfold(self):
        jobs = {"positions": [{"id": 7, "name": "Mechanical Engineer", "locations": ["Copper Cliff, ON, CA"], "canonicalPositionUrl": "https://vale.eightfold.ai/careers/job/7", "t_create": 1796141538}]}
        found, = source("vale").search(FakeWeb({"/jobs?": jobs}))
        self.assertEqual((found["place"], found["posted"]), ("Copper Cliff", "2026-12-01"))
        self.assertEqual(source("vale").search(FakeWeb({"/jobs?": {"positions": []}})), [])

    def test_direct_employers(self):
        job = {"title_exact": "Senior Mechanical Engineer", "location_exact": "Sudbury, ON", "date_new": "2026-10-23T22:07:18Z", "guid": "ABC", "title_slug": "senior-mechanical-engineer", "description": "**About**\n8+ years of experience"}
        found, = source("aecom").search(FakeWeb({"jobsyn": {"jobs": [job]}}))
        self.assertEqual((found["url"], found["posted"], found["text"]), ("https://aecom.jobs/sudbury-on/senior-mechanical-engineer/ABC/job/", "2026-10-23", "About\n8+ years of experience"))

    def test_wordpress(self):
        def post(title, text):
            return {"title": {"rendered": title}, "content": {"rendered": text}, "link": "https://example.org/1", "date": "2026-11-25T09:19:00"}
        posts = [post("Mechanical Engineer &#8211; Mining", "<p>We’ve opened a role in our Sudbury, Timmins, and North Bay offices for engineers.</p>"),
                 post("Mechanical Designer", "<p>Location: Barrie, Ontario</p><p>We operate facilities located in Collingwood, Sudbury, and Mexico.</p>")]
        found, = source("jlrichards").search(FakeWeb({"wp-json": posts}))
        self.assertEqual((found["title"], found["place"], found["also"], found["posted"]), ("Mechanical Engineer - Mining", "Sudbury", ["Timmins", "North Bay"], "2026-11-25"))

    def test_offices(self):
        self.assertEqual(sources.offices("This position can be performed from our Collingwood, Owen Sound, Sudbury or Cambridge offices."), ["Collingwood, ON", "Owen Sound, ON", "Sudbury, ON", "Cambridge, ON"])
        self.assertEqual(sources.offices("LOCATION: Lively, Ontario"), ["Lively, ON"])
        self.assertEqual(sources.offices("LOCATION: Barrie, Ontario\nWe operate five manufacturing facilities located in Sudbury"), [])

    def test_glencore(self):
        jobs = [{"title": "Senior Mechanical Engineer", "city": "Sudbury", "region": "Ontario", "jobId": "SV 11O - 1", "startDate": "2026-11-09T23:00:00.000+00:00", "endDate": "2027-01-15T23:00:00.000+00:00", "description": "<p>Text</p>"},
                {"title": "Mechanical Engineer", "city": "\u200b", "region": "\u200b", "locationTitle": "SUDBURY INTEGRATED NICKEL OPERATIONS (INO)", "highlights": ["Sudbury, Ontario. Canada"], "jobId": "2", "description": ""},
                {"title": "Mechanical Engineer", "city": "Raglan Mine", "region": "Quebec", "locationTitle": "Canada", "highlights": [], "jobId": "3"}]
        first, second = source("glencore").search(FakeWeb({"careers": {"data": jobs}}))
        self.assertEqual((first["closes"], first["url"]), ("2027-01-16", "https://www.glencore.com/en/careers/jobs/SV%2011O%20-%201"))
        self.assertEqual(second["place"], "Sudbury")

    def test_cima(self):
        head = '<ul class="jobLine"><li class="tableTitle">Job title</li><li>Location</li><li>Category</li><li>Sector</li><li>Post date</li></ul>'
        row = ('<ul class="jobLine"><li class="jobTitle"><a href="/en/careers/post-detail?post=7&#038;location=Sudbury%2C+ON">Mechanical Engineer</a></li><li>Sudbury, ON</li><li>Engineering</li><li>Energy</li><li>2026-12-07</li></ul>')
        web = FakeWeb({"query=": head + row + row.replace("Sudbury, ON", "Calgary, AB"), "post-detail": "<p>Menu</p><p>Reference number:</p><p>REF1</p><p>Salary range:</p><p>$81,520 - $112,090</p>"})
        found, = source("cima").search(web)
        self.assertEqual((found["url"], found["posted"]), ("https://www.cima.ca/en/careers/post-detail?post=7&location=Sudbury%2C+ON", "2026-12-07"))
        self.assertTrue(source("cima").read(web, found)["text"].endswith("$81,520 - $112,090"))

    def test_bamboohr(self):
        jobs = {"result": [{"id": "7", "jobOpeningName": "Intermediate Mechanical Designer", "location": {"city": "Greater Sudbury", "state": "Ontario"}}, {"id": "8", "jobOpeningName": "Cook", "location": None}]}
        details = {"result": {"jobOpening": {"description": "<p>4 to 10 years of relevant experience is required</p>", "compensation": "$80,000 to $ 100,000 CAD per annum", "datePosted": "2026-10-27"}}}
        web = FakeWeb({"/careers/list": jobs, "/careers/7/detail": details})
        found, = source("bestech").search(web)
        self.assertEqual((found["place"], found["url"]), ("Greater Sudbury", "https://bestech.bamboohr.com/careers/7"))
        read = source("bestech").read(web, found)
        self.assertEqual((read["pay"]["text"], read["posted"]), ("$80,000\u2013$100,000 a year", "2026-10-27"))
        self.assertEqual(source("bestech").search(FakeWeb({"list": {"result": []}})), [])

    def test_jazzhr(self):
        item = ('<ul class="list-group"><li class="list-group-item"><h3><a href="https://tullochengineering.applytojob.com/apply/1/Mechanical-Engineer"> Mechanical Engineer </a></h3>'
                "<ul class='list-inline'><li><i class='fa fa-map-marker'></i>Sudbury, ON, Canada</li><li><i class='fa fa-sitemap'></i>Engineering</li></ul></li></ul>")
        found, = source("tulloch").search(FakeWeb({"applytojob": item}))
        self.assertEqual((found["title"], found["place"]), ("Mechanical Engineer", "Sudbury"))


class Shared(unittest.TestCase):
    def test_a_page_that_says_the_job_is_closed(self):
        for text in ("<h1>This job is no longer available</h1>", "<p>Sorry, this position has expired.</p>", "<b>The job posting you are looking for is no longer active</b>"):
            with self.subTest(text), self.assertRaises(Gone):
                sources.open_ad(text)
        for text in ("<p>The posting stays open until the position has been filled.</p>", "<p>Apply before the job closes on January 16.</p>",
                     '<script>{"expired": "This job is no longer available"}</script><p>Mechanical Engineer</p>'):
            self.assertEqual(sources.open_ad(text), text)

    def test_every_source_has_its_own_id(self):
        ids = [source.id for source in sources.SOURCES]
        self.assertEqual(len(ids), len(set(ids)))

    def test_dates(self):
        for text, expected in {"2026-12-24T16:15:01+00:00": "2026-12-24", "Dec 24, 2026": "2026-12-24", "07 Dec 2026": "2026-12-07", "soon": "", None: ""}.items():
            self.assertEqual(sources.day(text), expected)

    def test_terms(self):
        for text, expected in {"Contract position based in Sudbury": "Contract", "Contract - 6 - 12 months - opportunity for extension": "Contract", "6 - 12 month contract opportunity": "Contract", "Job type Contract": "Contract",
                               "Permanent, full-time. You will manage contracts and contractors.": "", "Review contract documents": ""}.items():
            self.assertEqual(sources.terms(text), expected, text)


if __name__ == "__main__":
    unittest.main()
