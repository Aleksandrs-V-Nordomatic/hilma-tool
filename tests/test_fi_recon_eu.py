"""The TED control sets apart a notice an EU institution bought.

The European Chemicals Agency sits in Helsinki and the Commission has a representation there, so
their notices reach TED with a Finnish lead buyer, but they send to TED themselves and Hilma never
holds them. TED and Hilma are both served from memory, as in test_fi_recon.py.
"""
import json
import os
import sys
import unittest

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))

import fi_recon
import net


def _count(value):
    """asked/matched may be carried as a number or as the list of numbers."""
    return value if isinstance(value, int) else len(value)


class FinancialRegulation(unittest.TestCase):
    def test_the_three_celex_numbers(self):
        self.assertEqual(set(fi_recon.FINANCIAL_REGULATION),
                         {"32024R2509", "32018R1046", "32012R0966"})
        self.assertIsInstance(fi_recon.FINANCIAL_REGULATION, tuple)


class AskingTed(unittest.TestCase):
    def setUp(self):
        self._open = net.open_url
        self.addCleanup(setattr, net, "open_url", self._open)
        self.requests = []

    def serve(self, notices):
        def open_url(request, *a, **k):
            self.requests.append(request)
            return {"notices": notices}, {}
        net.open_url = open_url

    def notice(self, number, basis=(), buyers=()):
        return {"publication-number": number, "legal-basis": list(basis),
                "organisation-identifier-buyer": list(buyers)}

    def test_each_financial_regulation_sets_a_notice_apart(self):
        self.serve([self.notice("849830-2026", ["32024R2509"], ["2139942-8"]),
                    self.notice("849831-2026", ["32018R1046"], ["2139942-8"]),
                    self.notice("849832-2026", ["32012R0966"], ["2139942-8"]),
                    self.notice("849833-2026", ["32014L0024"], ["2139942-8"])])
        found = fi_recon.eu_institutions(
            ["849830-2026", "849831-2026", "849832-2026", "849833-2026"])
        self.assertEqual(found, {"849830-2026", "849831-2026", "849832-2026"})

    def test_any_legal_basis_value_counts(self):
        self.serve([self.notice("849830-2026", ["32014L0024", "32024R2509"], ["2139942-8"])])
        self.assertEqual(fi_recon.eu_institutions(["849830-2026"]), {"849830-2026"})

    def test_a_lead_buyer_named_by_letters_counts(self):
        self.serve([self.notice("849830-2026", ["32014L0024"], ["ECHA"]),
                    self.notice("849831-2026", [], ["COM"])])
        self.assertEqual(fi_recon.eu_institutions(["849830-2026", "849831-2026"]),
                         {"849830-2026", "849831-2026"})

    def test_a_business_id_or_a_registry_id_does_not_count(self):
        self.serve([self.notice("849830-2026", ["32014L0024"], ["2139942-8"]),
                    self.notice("849831-2026", ["32014L0024"], ["000-2013-K39980"])])
        self.assertEqual(fi_recon.eu_institutions(["849830-2026", "849831-2026"]), set())

    def test_only_the_first_buyer_is_the_lead(self):
        self.serve([self.notice("849830-2026", ["32014L0024"], ["2139942-8", "ECHA"])])
        self.assertEqual(fi_recon.eu_institutions(["849830-2026"]), set(),
                         "an EU institution among the joint buyers is not the lead buyer")

    def test_a_notice_without_buyer_or_basis_does_not_count(self):
        self.serve([{"publication-number": "849830-2026"}])
        self.assertEqual(fi_recon.eu_institutions(["849830-2026"]), set())

    def test_only_numbers_asked_about_are_returned(self):
        self.serve([self.notice("849830-2026", ["32024R2509"], ["ECHA"]),
                    self.notice("849999-2026", ["32024R2509"], ["COM"])])
        self.assertEqual(fi_recon.eu_institutions(["849830-2026"]), {"849830-2026"})

    def test_the_request_names_the_numbers_and_the_fields(self):
        self.serve([])
        fi_recon.eu_institutions(["849830-2026", "849831-2026"])
        self.assertEqual(len(self.requests), 1)
        payload = json.loads(self.requests[0].data)
        self.assertEqual(payload["query"], "publication-number IN (849830-2026 849831-2026)")
        for field in ("publication-number", "legal-basis", "organisation-identifier-buyer"):
            self.assertIn(field, payload["fields"])

    def test_numbers_are_asked_in_batches_of_a_hundred(self):
        numbers = ["%06d-2026" % (800000 + i) for i in range(150)]
        self.serve([self.notice(numbers[0], ["32024R2509"]),
                    self.notice(numbers[149], [], ["ECHA"])])
        found = fi_recon.eu_institutions(numbers)
        self.assertEqual(len(self.requests), 2)
        asked = []
        for request in self.requests:
            query = json.loads(request.data)["query"]
            inside = query[query.index("(") + 1:query.rindex(")")].split()
            self.assertLessEqual(len(inside), 100)
            asked.extend(inside)
        self.assertEqual(sorted(asked), sorted(numbers))
        self.assertEqual(found, {numbers[0], numbers[149]})


class TheControlSetsApart(unittest.TestCase):
    def setUp(self):
        self.saved = (fi_recon.ted_notices, fi_recon.in_hilma, fi_recon.eu_institutions,
                      fi_recon.statistics)
        self.addCleanup(self.restore)
        fi_recon.statistics = lambda: {}
        self.eu_asked = []

    def restore(self):
        (fi_recon.ted_notices, fi_recon.in_hilma, fi_recon.eu_institutions,
         fi_recon.statistics) = self.saved

    def eu(self, institutions):
        def eu_institutions(numbers, *a, **k):
            numbers = list(numbers)
            self.eu_asked.append(numbers)
            return set(numbers) & set(institutions)
        fi_recon.eu_institutions = eu_institutions

    def ted(self, report):
        return [c for c in report["controls"] if c["control"] == "TED"][0]

    def test_an_eu_institutions_notice_never_makes_the_day_short(self):
        fi_recon.ted_notices = lambda d: (2, ["778153-2026", "849830-2026"], [])
        fi_recon.in_hilma = lambda numbers, d: set(numbers) & {"778153-2026"}
        self.eu({"849830-2026"})
        report = fi_recon.run("2026-11-09", records=[], count=0)
        ted = self.ted(report)
        self.assertTrue(ted["ok"])
        self.assertEqual(ted["eu_institution"], ["849830-2026"])
        self.assertNotIn("849830-2026", ted["missing"])
        self.assertEqual(_count(ted["asked"]), 1)
        self.assertEqual(_count(ted["matched"]), 1)
        self.assertEqual(len(self.eu_asked), 1)
        self.assertIn("849830-2026", self.eu_asked[0])
        self.assertNotIn("778153-2026", self.eu_asked[0], "only the missing ones are asked")
        self.assertIn("+1 EU institution", fi_recon.line(report))

    def test_the_list_is_sorted(self):
        fi_recon.ted_notices = lambda d: (3, ["849832-2026", "778153-2026", "849830-2026"], [])
        fi_recon.in_hilma = lambda numbers, d: set(numbers) & {"778153-2026"}
        self.eu({"849830-2026", "849832-2026"})
        ted = self.ted(fi_recon.run("2026-11-09", records=[], count=0))
        self.assertEqual(ted["eu_institution"], ["849830-2026", "849832-2026"])
        self.assertTrue(ted["ok"])
        self.assertEqual(_count(ted["asked"]), 1)

    def test_a_missing_notice_no_eu_institution_bought_still_fails(self):
        fi_recon.ted_notices = lambda d: (3, ["778153-2026", "849830-2026", "779999-2026"], [])
        fi_recon.in_hilma = lambda numbers, d: set(numbers) & {"778153-2026"}
        self.eu({"849830-2026"})
        ted = self.ted(fi_recon.run("2026-11-09", records=[], count=0))
        self.assertFalse(ted["ok"])
        self.assertIn("779999-2026", ted["missing"])
        self.assertNotIn("849830-2026", ted["missing"])
        self.assertEqual(ted["eu_institution"], ["849830-2026"])
        self.assertEqual(_count(ted["asked"]), 2)
        self.assertEqual(_count(ted["matched"]), 1)

    def test_nothing_missing_sends_no_extra_request(self):
        fi_recon.ted_notices = lambda d: (1, ["778153-2026"], [])
        fi_recon.in_hilma = lambda numbers, d: set(numbers)

        def never(*a, **k):
            raise AssertionError("eu_institutions asked although nothing was missing")
        fi_recon.eu_institutions = never
        report = fi_recon.run("2026-11-09", records=[], count=0)
        ted = self.ted(report)
        self.assertTrue(ted["ok"])
        self.assertFalse(ted.get("eu_institution"), "nothing is set apart")
        self.assertNotIn("EU institution", fi_recon.line(report))

    def test_led_abroad_and_eu_institution_are_both_set_apart(self):
        fi_recon.ted_notices = lambda d: (
            3, ["778153-2026", "778712-2026", "849830-2026"], ["778712-2026"])
        fi_recon.in_hilma = lambda numbers, d: set(numbers) & {"778153-2026"}
        self.eu({"849830-2026"})
        report = fi_recon.run("2026-11-09", records=[], count=0)
        ted = self.ted(report)
        self.assertTrue(ted["ok"])
        self.assertEqual(ted["led_abroad"], ["778712-2026"])
        self.assertEqual(ted["eu_institution"], ["849830-2026"])
        self.assertEqual(_count(ted["asked"]), 1)
        text = fi_recon.line(report)
        self.assertIn("+1 led abroad", text)
        self.assertIn("+1 EU institution", text)


if __name__ == "__main__":
    unittest.main()
