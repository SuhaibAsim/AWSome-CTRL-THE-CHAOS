import unittest

import helpers  # noqa: F401  (adds repo root to sys.path)
from mohalla_run.parser import DeterministicParser
from mohalla_run.reference import load_reference

from helpers import ACCEPTANCE_TEXT


class ParserTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.p = DeterministicParser(load_reference())

    def items(self, res):
        return [(l.sku, l.quantity, l.issue) for l in res.lines]

    def assert_acceptance(self, res):
        self.assertEqual(self.items(res), [("ATTA", 2.0, None), ("DOODH", 1.0, None)])
        self.assertEqual(res.area, "Gali 4")
        self.assertEqual(res.hour, 18)
        self.assertIsNone(res.day_offset, "'kal pay karunga' must not move delivery to tomorrow")
        self.assertEqual(res.payment, "udhaar")

    def test_acceptance_roman_urdu(self):
        self.assert_acceptance(self.p.parse(ACCEPTANCE_TEXT))

    def test_acceptance_urdu_script(self):
        self.assert_acceptance(self.p.parse("۲ کلو آٹا اور ۱ لیٹر دودھ، گلی ۴، شام ۶ بجے، کل پیسے دوں گا۔"))

    def test_acceptance_english(self):
        self.assert_acceptance(self.p.parse("2 kg flour and 1 litre milk to Street 4 at 6 pm, I'll pay tomorrow"))

    def test_kal_de_doon_ga_is_credit(self):
        res = self.p.parse("2 kilo atta aur 1 litre doodh, gali no 4, sham 6 bje. kal de doon ga")
        self.assertEqual(res.payment, "udhaar")
        self.assertIsNone(res.day_offset)

    def test_kal_with_time_is_delivery_day(self):
        res = self.p.parse("3 kilo chawal, Gali 5, kal shaam 6 baje, cash")
        self.assertEqual((res.day_offset, res.hour, res.payment), (1, 18, "cash"))

    def test_kal_de_dena_is_not_credit(self):
        res = self.p.parse("kal de dena atta 2 kilo gali 4")
        self.assertIsNone(res.payment)
        self.assertEqual(res.day_offset, 1)

    def test_ambiguous_daal(self):
        res = self.p.parse("1 kilo daal aur 2 litre doodh, Gali 7, kal subah 10 baje, cash")
        self.assertEqual(res.lines[0].issue, "ambiguous")
        self.assertEqual(sorted(res.lines[0].candidates), ["DAAL_CHANA", "DAAL_MASOOR"])
        self.assertEqual((res.day_offset, res.hour), (1, 10))

    def test_missing_fields(self):
        res = self.p.parse("atta aur cheeni bhej do")
        self.assertEqual(self.items(res), [("ATTA", None, "missing_quantity"), ("CHEENI", None, "missing_quantity")])
        self.assertIsNone(res.area)
        self.assertIsNone(res.hour)
        self.assertIsNone(res.payment)

    def test_units_and_number_words(self):
        res = self.p.parse("12 anday, aadha kilo dahi, 1 pao tamatar, do kilo atta, 4 number gali, 7pm, jazzcash")
        got = {l.sku: l.quantity for l in res.lines}
        self.assertEqual(got, {"ANDAY": 1.0, "DAHI": 0.5, "TAMATAR": 0.25, "ATTA": 2.0})
        self.assertEqual((res.area, res.hour, res.payment), ("Gali 4", 19, "digital"))

    def test_de_do_is_not_a_quantity(self):
        res = self.p.parse("doodh de do, Gali 2")
        self.assertEqual(self.items(res), [("DOODH", None, "missing_quantity")])

    def test_unknown_item(self):
        res = self.p.parse("2 kilo mutton aur 1 kilo cheeni, Main Bazaar, 5 baje, cash")
        issues = {l.issue for l in res.lines}
        self.assertIn("unknown_item", issues)
        self.assertEqual(res.area, "Main Bazaar")

    def test_reply_shapes(self):
        self.assertEqual(self.p.parse("2").choice_number, 2)
        self.assertEqual(self.p.parse("۱").choice_number, 1)
        self.assertTrue(self.p.parse("theek hai").affirmation)
        self.assertEqual(self.p.parse("2 kilo").bare_quantities, [(2.0, "kilo")])
        self.assertEqual(self.p.parse("shared delivery").delivery_mode, "shared")

    def test_khate_mein_likh_do(self):
        res = self.p.parse("do kilo atta, house 12 gali 4, saade 6 baje, khate mein likh do")
        self.assertEqual((res.payment, res.house, res.hour, res.minute), ("udhaar", "12", 18, 30))


if __name__ == "__main__":
    unittest.main()
