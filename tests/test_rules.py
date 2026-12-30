"""The rules, checked against how real ads word things. Run: python -m unittest discover tests"""
import unittest

from jobboard import rules


class Titles(unittest.TestCase):
    def test_sections(self):
        for title, expected in {
            "Mechanical Engineer": 1, "Mechanical Engineer – Mining": 1, "Senior Mechanical HVAC Engineer, Resources": 1,
            "Lead Mechanical Engineer, Resources": 1, "Senior Mechanical Engineering Lead, Mining": 1, "Mine Mechanical Infrastructure Engineer": 1,
            "Building Systems Mechanical Engineer": 1, "Graduate Mechanical Engineer, Nuclear": 1, "Engineer, Mechanical": 1, "Mechanical EIT": 1,
            "Mechanical Design Engineer": 1, "Ingénieur(e) mécanique": 1, "Ingénieure en mécanique du bâtiment": 1, "Electro-Mechanical Engineer": 1,
            "Intermediate Mechanical Engineer": 2, "Mechanical Intermediate Engineer": 2, "Intermediate/Senior Mechanical Engineer": 2,
            "Ingénieur mécanique intermédiaire": 2, "Mechanical Engineer (Intermediate)": 2,
            "Mechanical Designer": 3, "Senior Mechanical / Layout Designer (Sudbury)": 3, "Mechanical Layout Designer": 3, "Mechanical Designer, Mining": 3,
            "Mechanical Drafter/Designer": 3, "Mining & Infrastructure Mechanical Design Specialist": 3, "Concepteur(trice) mécanique": 3,
            "Intermediate Mechanical Designer": 4, "Mechanical Designer - Intermediate": 4,
        }.items():
            self.assertEqual(rules.section(title), expected, title)

    def test_other_jobs(self):
        for title in ("Senior Rock Mechanics Engineer", "Geomechanical Engineer", "Mechanical Engineering Technologist", "Mechanical Technician",
                      "Mechanical Engineering Co-op Student", "Mechanical/mining Engineering Co-op Student", "Mechanical Planner", "Supervisor, Maintenance (mechanical)",
                      "Heavy Equipment Mechanic", "Electrical Engineer", "Electrical Designer", "Mechanical Sales Engineer", "Professor, Mechanical Engineer",
                      "Mechanical Commissioning Supervisor", "Field Technician- Electrical/mechanical", "Stationary Engineer - Mechanical", "Junior Mechanical Drafter (Mining)",
                      "Senior Mechanical", "2027 Mechanical Engineer Intern", "", None):
            self.assertIsNone(rules.section(title), title)

    def test_levels(self):
        for title, expected in {"Senior Mechanical Engineer": "senior", "Lead Mechanical Engineer": "senior", "Mechanical Engineer": "regular", "Mechanical Intermediate Engineer": "intermediate",
                                "Graduate Mechanical Engineer, Nuclear": "junior", "Mechanical EIT": "junior"}.items():
            self.assertEqual(rules.level(title), expected, title)


class Places(unittest.TestCase):
    def test_the_area(self):
        for where, expected in {
            "Sudbury, ON, Canada": "Sudbury", "Greater Sudbury": "Greater Sudbury", "Greater Sudbury (ON)": "Greater Sudbury", "Lively, ON": "Lively", "Lively (ON)": "Lively",
            "Espanola, Ontario": "Espanola", "Estaire, ON": "Estaire", "Chelmsford, ON": "Chelmsford", "Val Caron, ON": "Val Caron", "Hanmer, ON": "Hanmer",
            "Copper Cliff, Greater Sudbury, ON": "Copper Cliff", "Falconbridge, Greater Sudbury, Ontario": "Falconbridge", "P3N 1B2, ON, Canada": "Val Caron", "P3Y 1L7": "Lively",
            "Sudbury, On, CA": "Sudbury", "SUDBURY INTEGRATED NICKEL OPERATIONS (INO)": "Sudbury", "Nairn Centre, ON": "Nairn Centre", "CA/ON/Sudbury (33 Mackenzie St)": "Sudbury",
        }.items():
            self.assertEqual(rules.place(where), expected, where)

    def test_elsewhere(self):
        for where in ("Sudbury, MA", "Sudbury, Massachusetts, USA", "Sudbury, Suffolk, United Kingdom", "Chelmsford, Essex, England", "Warren, MI", "Lively, VA", "Hanmer Springs, New Zealand",
                      "Saskatoon, SK", "North Bay, ON", "Sturgeon Falls (ON)", "Not Available", "Toronto, ON, Canada", "Warren", "", None):
            self.assertIsNone(rules.place(where), where)

    def test_a_local_site_can_leave_out_the_province(self):
        self.assertEqual(rules.place("Warren", local=True), "Warren")
        self.assertEqual(rules.place("Val Caron", local=True), "Val Caron")
        self.assertIsNone(rules.place("Little Current", local=True))


    def test_the_town_named_in_the_ad(self):
        self.assertEqual(rules.exact_place("The position will be based in Falconbridge, Greater Sudbury, Ontario. This is a full-time position."), "Falconbridge")
        self.assertIsNone(rules.exact_place("The role is based in Sudbury, Ontario."))
        self.assertIsNone(rules.exact_place("Our office is on Falconbridge Road."))


class Experience(unittest.TestCase):
    def check(self, text, low, high=None, optional=False):
        found = rules.experience(text)
        self.assertIsNotNone(found, text)
        self.assertEqual((found["low"], found["high"], found["optional"]), (low, high, optional), text)

    def test_real_wording(self):
        self.check("Are you a resourceful, dynamic, and driven Mechanical Engineer with over 5 years of experience in the mining and mineral processing sector?", 5)
        self.check("will have a minimum of 8 years’ experience in an industrial, process-based environment, an", 8)
        self.check("Prerequisites\n5-7 years’ experience within an engineering consulting, EPCM, mining house", 5, 7)
        self.check("SLR Consulting is seeking a Senior Mechanical Engineer with approximately 8–15 years of experience.\nEight to fifteen years of mechanical engineering experience", 8, 15)
        self.check("Five or more years of building mechanical engineering experience", 5)
        self.check("Bachelor of Engineering Degree or equivalent 4+ years of engineering design experience within mining", 4)
        self.check("4 years + experience with solidworks minimum Design of mobile equipment is asset", 4)
        self.check("8 years of experience in mechanical engineering with a focus on mining operations", 8)
        self.check("Approximately 5 to 10 years of relevant experience required", 5, 10)
        self.check("Minimum of 6 years of experience in a heavy industrial design and layout, EPCM environment", 6)
        self.check("Minimum 10 years of experience in mechanical engineering", 10)
        self.check("10+ years in a mining environment", 10)
        self.check("Must have five (5) years of related experience.", 5)
        self.check("Au moins cinq ans d'expérience en conception mécanique", 5)
        self.check("Entre 5 et 8 ans d'expérience", 5, 8)
        self.check("Education\nBachelor's degree\nExperience\n5 years or more", 5)
        self.check("Experience required:\n3 years to less than 5 years", 3)

    def test_the_main_requirement_counts(self):
        self.check("Minimum of 4 years of experience in a heavy industrial design and layout\nMinimum of 1 years’ experience with Bentley, Openplant, or 3D Microstation", 4)
        self.check("10 years of experience, with at least 3 years in a leadership role", 10)
        self.check("5+ years of experience as a mechanical engineer. 10 years of mining experience is an asset.", 5)
        self.check("5 years of experience with a degree or 10 years of experience with a diploma", 5)
        self.check("Intermediate: 5-9 years of experience\nSenior: 10+ years of experience", 5, 9)
        self.check("Applicants need a related diploma, up to two years of drafting or co-op experience", 0, 2)
        self.check("Experience:\nWelding: 5 years (preferred)", 5, None, True)
        self.check("Preferred 5+ years of experience in the design and/or manufacturing of heavy mobile equipment within mining, construction or comparable sectors", 5, None, True)
        self.check("Minimum of 6 years of experience in a heavy industrial design and layout, EPCM environment is preferred", 6)
        self.check("10+ years of experience in mining is an asset", 10, None, True)
        self.check("10+ years of experience, and a P.Eng. is an asset", 10)
        self.check("10+ years of experience and a P.Eng. designation is preferred", 10)
        self.check("Approximately 8-15 years of mechanical engineering experience, preferably within the mining, mineral processing, or heavy industrial sectors.", 8, 15)
        self.check("Minimum 5 years of experience, 10 years preferred", 5)

    def test_other_years_dont_count(self):
        for text in (
            "BESTECH is an innovative multi-disciplinary engineering services firm with over 25 years of proven success across many engineering disciplines.",
            "With more than 70 years of business and technical expertise in mining, energy, and infrastructure",
            "Over the past 35 years, TULLOCH has built a robust multi-disciplinary consulting engineering firm. Experience the difference.",
            "The program spans 2 years and includes two structured rotations, providing exposure and experience",
            "3-5 weeks of vacation, based on years of relevant experience", "We have 15 years of experience serving mines.",
            "3-year college diploma in mechanical engineering technology is required", "This is a 2 year contract. Experience in mining is required.",
            "Must be at least 18 years of age.", "Minimum 3 years clean driving record", "Demonstrated mechanical engineering experience in mining", "", None,
        ):
            self.assertIsNone(rules.experience(text), text)

    def test_text(self):
        self.assertEqual(rules.experience("8-15 years of experience")["text"], "8–15 years")
        self.assertEqual(rules.experience("5+ years of experience")["text"], "5+ years")
        self.assertEqual(rules.experience("up to 2 years of experience")["text"], "Up to 2 years")


class Pay(unittest.TestCase):
    def check(self, text, low, high, unit="year", **options):
        found = rules.pay(text, **options)
        self.assertIsNotNone(found, text)
        self.assertEqual((found["low"], found["high"], found["unit"]), (low, high, unit), text)

    def test_real_wording(self):
        self.check("Salary range:\nIntermediate range – $87,000- $120,000", 87000, 120000)
        self.check("Range of Pay: $143,689 to $160,593 including annual variable compensation bonus.", 143689, 160593)
        self.check("Pay Range $90,000 - $130,000 annually.", 90000, 130000)
        self.check("Base salary range: $65,000 - $100,000 At Hatch, we are committed", 65000, 100000)
        self.check("The salary range for this role is between $60K - $70K.", 60000, 70000)
        self.check("Salary Range CAD 47 57 per Hour Location Greater Sudbury", 47, 57, "hour")
        self.check("Target hourly pay range: CAD $47 to $57", 47, 57, "hour")
        self.check("Attention to detail Pay: $20.00-$30.00 per… Contract", 20, 30, "hour")
        self.check("The pay range for this role is $60 - $80/hour depending on experience", 60, 80, "hour")
        self.check("Salaire : 90 000 $ à 120 000 $ par an", 90000, 120000)
        self.check("The salary is $95,000 per year", 95000, 95000)
        self.check("Salary: up to $95,000", None, 95000)
        self.check("Salary starting at $85,000", 85000, None)

    def test_ontarios_row(self):
        table = ("Annual salary ranges (CAD): AB, BC, NT, NU, SK & YT: $126,000 - $166,900\nMB & ON: $114,900 - $158,300\nNB, NL, NS, PEI & QC: $113,800 - $151,100")
        self.check(table, 114900, 158300)
        self.assertIsNone(rules.pay("Annual salary range AB & BC: $126,000 - $166,900"))
        # In French, nothing right next to Ontario's row says that it's about pay.
        self.check("Rémunération\nFourchettes salariales annuelles en dollars canadiens :\nAB, BC, NT, NU, SK & YT : 106,800 $ - 141,400 $\nMB & ON : 97,400 $ - 134,100 $\n"
                   "NB, NL, NS, PEI & QC : 96,400 $ - 128,100 $\nDivulgation : Le salaire final attribué à ce poste peut différer", 97400, 134100)
        self.check("Salary by province\nAlberta: $100,000 - $120,000\nBritish Columbia: $101,000 - $121,000\nManitoba: $102,000 - $122,000\nQuebec: $103,000 - $123,000\nOntario: $104,000 - $124,000", 104000, 124000)
        self.check("Salary: Ontario: $95,000 - $115,000. Signing bonus $5,000 - $10,000 in Alberta", 95000, 115000)

    def test_shown_by_a_site(self):
        self.check("CA$124,000.00–CA$159,000.00 yearly", 124000, 159000, shown_as_pay=True)
        self.check("CA$34.00–CA$43.00 hourly", 34, 43, "hour", shown_as_pay=True)
        self.check("CA$110,334.00 yearly", 110334, 110334, shown_as_pay=True)
        self.check("$87,000 - $120,000/year", 87000, 120000, shown_as_pay=True)
        self.check("$29.35 to $72.12 hourly", 29.35, 72.12, "hour", shown_as_pay=True)
        self.check("$114,000.00 annually", 114000, 114000, shown_as_pay=True)
        self.assertIsNone(rules.pay("$5,000.00 commission per sale", shown_as_pay=True))

    def test_other_money_isnt_pay(self):
        for text in ("AECOM is a Fortune 500 firm that had revenue of $16.1 billion in fiscal year 2025.", "$5000 Sign On Bonus", "Health spending account of $1,000 per year", "Managing projects worth $50,000 to $500,000",
                     "Leading a $25 million project", "$250 Annual Safety Shoe allowance", "Rémunération et avantages : Allocation annuelle de 250 $ pour les bottes de sécurité", "Competitive pay. $500 annual wellness account", "", None):
            self.assertIsNone(rules.pay(text), text)

    def test_from_data(self):
        self.assertEqual(rules.pay_from_data(90000, 130000, "YEAR")["text"], "$90,000–$130,000 a year")
        self.assertEqual(rules.pay_from_data("47", "57", "HOUR")["text"], "$47–$57 an hour")
        self.assertIsNone(rules.pay_from_data(None, None, "YEAR"))
        self.assertIsNone(rules.pay_from_data(0, 0, "YEAR"))

    def test_verdict(self):
        for text, expected in {"$87,000 - $120,000/year": "part", "$90,000 - $120,000/year": "all", "$72,400 - $89,999/year": "under", "$47 - $57/hour": "all", "$20 - $30/hour": "under",
                               "$110,334 yearly": "all", "$40 - $50/hour": "part"}.items():
            self.assertEqual(rules.pay_verdict(rules.pay(text, shown_as_pay=True)), expected, text)


class Text(unittest.TestCase):
    def test_html(self):
        self.assertEqual(rules.text_of("<p>Salary:&nbsp;<b>$90,000</b></p><ul><li>5 years’ experience</li><li>P.Eng.</li></ul><script>x</script>"), "Salary: $90,000\n5 years' experience\nP.Eng.")
        self.assertEqual(rules.text_of("&lt;p&gt;Hello&lt;/p&gt;&lt;p&gt;there&lt;/p&gt;"), "Hello\nthere")


if __name__ == "__main__":
    unittest.main()
