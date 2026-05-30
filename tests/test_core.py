"""Unit tests for ChemX Transaction Documents V9.

Run from the repo root::

    python -m unittest discover tests -v

Each test fixture uses an isolated temp directory for the DB and the master
key, so the suite is hermetic and parallel-safe.
"""

from __future__ import annotations

import sys
import tempfile
import time
import unittest
from datetime import datetime
from decimal import Decimal
from pathlib import Path

# Make package importable from the repo root.
REPO_ROOT = Path(__file__).resolve().parents[1]
if str(REPO_ROOT) not in sys.path:
    sys.path.insert(0, str(REPO_ROOT))


def _redirect_paths_to_tmp() -> Path:
    """Redirect DB + secrets to a temp dir before importing the package."""
    tmp_root = Path(tempfile.mkdtemp(prefix="chemx-tests-"))
    db_path = tmp_root / "test.db"
    secrets_dir = tmp_root / "secrets"
    secrets_dir.mkdir()
    from transaction_docs import config as _cfg
    _cfg.DB_PATH = db_path
    _cfg.SECRETS_DIR = secrets_dir
    _cfg.MASTER_KEY_PATH = secrets_dir / "master.key"
    # Crypto already imported config; re-bind the module-level constants.
    from transaction_docs import crypto as _crypto
    _crypto.MASTER_KEY_PATH = _cfg.MASTER_KEY_PATH
    _crypto.SECRETS_DIR = _cfg.SECRETS_DIR
    _crypto.reset_cache_for_tests()
    return tmp_root


_TMP_ROOT = _redirect_paths_to_tmp()

from pydantic import ValidationError  # noqa: E402

from transaction_docs import auth  # noqa: E402
from transaction_docs import crypto  # noqa: E402
from transaction_docs import database as db  # noqa: E402
from transaction_docs import logic  # noqa: E402
from transaction_docs import utils  # noqa: E402
from transaction_docs.validation import TransactionInput  # noqa: E402


def setUpModule() -> None:
    db.init_db(seed=False)


# ---------------------------------------------------------------------------
# Crypto.
# ---------------------------------------------------------------------------


class TestCrypto(unittest.TestCase):
    def test_roundtrip(self):
        ct = crypto.encrypt_str("JBSWY3DPEHPK3PXP")
        self.assertEqual(crypto.decrypt_str(ct), "JBSWY3DPEHPK3PXP")

    def test_unicode_roundtrip(self):
        ct = crypto.encrypt_str("ñoño-£€¥-secret")
        self.assertEqual(crypto.decrypt_str(ct), "ñoño-£€¥-secret")

    def test_tampered_token_rejected(self):
        ct = crypto.encrypt_str("secret-value")
        tampered = ct[:-5] + ("AAAAA" if not ct.endswith("AAAAA") else "BBBBB")
        with self.assertRaises(ValueError):
            crypto.decrypt_str(tampered)

    def test_empty_input_raises(self):
        with self.assertRaises(ValueError):
            crypto.decrypt_str("")


# ---------------------------------------------------------------------------
# Utils.
# ---------------------------------------------------------------------------


class TestVehicleNormalization(unittest.TestCase):
    def test_hyphenated(self):
        self.assertEqual(
            utils.normalize_vehicle_for_weight("GJ-12-BZ-6369"),
            "GJ-12-BZ-6369",
        )

    def test_compact(self):
        self.assertEqual(
            utils.normalize_vehicle_for_weight("GJ12BZ6369"),
            "GJ-12-BZ-6369",
        )

    def test_lowercase(self):
        self.assertEqual(
            utils.normalize_vehicle_for_weight("gj12bz6369"),
            "GJ-12-BZ-6369",
        )

    def test_short_padded(self):
        self.assertEqual(
            utils.normalize_vehicle_for_weight("GJ-12-B-1"),
            "GJ-12-B-0001",
        )

    def test_invalid_raises(self):
        with self.assertRaises(ValueError):
            utils.normalize_vehicle_for_weight("not-a-vehicle")


class TestInvoiceParsing(unittest.TestCase):
    def test_serial(self):
        self.assertEqual(utils.extract_invoice_serial("GT/001030"), 1030)

    def test_lowercase_prefix(self):
        self.assertEqual(utils.extract_invoice_serial("gt/42"), 42)

    def test_invoice_serial_4_pads(self):
        self.assertEqual(utils.invoice_serial_4("GT/42"), "0042")

    def test_invoice_serial_4_truncates(self):
        self.assertEqual(utils.invoice_serial_4("GT/123456"), "3456")

    def test_missing_prefix_raises(self):
        with self.assertRaises(ValueError):
            utils.extract_invoice_serial("INV/1234")

    def test_fy_prefix(self):
        self.assertEqual(utils.fy_prefix(datetime(2026, 1, 12)), "25")
        self.assertEqual(utils.fy_prefix(datetime(2026, 5, 12)), "26")

    def test_challan_composition(self):
        self.assertEqual(
            utils.challan_no_from_invoice("GT/001030", datetime(2026, 1, 12)),
            "251030",
        )


class TestIndianMoney(unittest.TestCase):
    def test_below_1000(self):
        self.assertEqual(
            utils.indian_number_format(Decimal("999.50")), "999.50"
        )

    def test_lakh_grouping(self):
        self.assertEqual(
            utils.indian_number_format(Decimal("1234567.89")),
            "12,34,567.89",
        )

    def test_negative_signed(self):
        self.assertEqual(
            utils.indian_number_format(Decimal("-1234567")),
            "-12,34,567.00",
        )

    def test_rupee_symbol(self):
        self.assertEqual(
            utils.rupee_indian(Decimal("1234.56")), "\u20b9 1,234.56"
        )


class TestAmountToWords(unittest.TestCase):
    def test_zero(self):
        self.assertEqual(utils.amount_to_indian_words(Decimal("0")), "Zero Only")

    def test_one_lakh(self):
        self.assertEqual(
            utils.amount_to_indian_words(Decimal("100000")), "One Lakh Only"
        )

    def test_complex(self):
        self.assertEqual(
            utils.amount_to_indian_words(Decimal("1234567")),
            "Twelve Lakhs Thirty Four Thousand Five Hundred Sixty Seven Only",
        )


class TestSplitAddress(unittest.TestCase):
    def test_pipe_splits(self):
        self.assertEqual(
            utils.split_address("LINE 1|LINE 2"), ["LINE 1", "LINE 2"]
        )

    def test_overflow_folds_into_last(self):
        result = utils.split_address("A|B|C-PIN", max_lines=2)
        self.assertEqual(result[0], "A")
        self.assertIn("B", result[1])
        self.assertIn("C-PIN", result[1])

    def test_blank_pads(self):
        self.assertEqual(utils.split_address("", max_lines=2), ["", ""])


class TestOrdinalSuffix(unittest.TestCase):
    def test_cases(self):
        for day, suffix in {
            1: "st", 2: "nd", 3: "rd", 4: "th",
            11: "th", 12: "th", 13: "th",
            21: "st", 22: "nd", 23: "rd",
        }.items():
            self.assertEqual(utils.ordinal_suffix(day), suffix, day)


class TestGstinValidator(unittest.TestCase):
    def test_valid(self):
        self.assertTrue(utils.is_valid_gstin("24AAACG8436D1ZW"))

    def test_invalid(self):
        self.assertFalse(utils.is_valid_gstin("nope"))
        self.assertFalse(utils.is_valid_gstin(""))


# ---------------------------------------------------------------------------
# Auth.
# ---------------------------------------------------------------------------


class TestPasswordPolicy(unittest.TestCase):
    def test_strong_ok(self):
        ok, _ = auth.assess_password_strength("StrongPass123!")
        self.assertTrue(ok)

    def test_too_short(self):
        ok, msg = auth.assess_password_strength("Aa1!")
        self.assertFalse(ok)
        self.assertIn("at least", msg)

    def test_too_few_classes(self):
        ok, msg = auth.assess_password_strength("alllowercase")
        self.assertFalse(ok)
        self.assertTrue("three of" in msg or "3 of" in msg)

    def test_overlong(self):
        ok, msg = auth.assess_password_strength("Aa1!" + "x" * 1005)
        self.assertFalse(ok)


class TestAuthRoundtrip(unittest.TestCase):
    def test_hash_verify(self):
        h, algo = auth.hash_password("StrongPass123!")
        self.assertIn(algo, ("argon2id", "bcrypt-2b"))
        self.assertTrue(auth.verify_password("StrongPass123!", h, algo))
        self.assertFalse(auth.verify_password("wrong", h, algo))

    def test_short_pwd_rejected(self):
        with self.assertRaises(ValueError):
            auth.hash_password("Aa1!")

    def test_totp_roundtrip(self):
        import pyotp
        s = auth.generate_totp_secret()
        c = pyotp.TOTP(s).now()
        self.assertTrue(auth.verify_totp(s, c))

    def test_totp_rejects_garbage(self):
        self.assertFalse(auth.verify_totp("BASE32SECRET", "abcdef"))

    def test_username_normalization(self):
        self.assertEqual(auth.normalize_username(" Admin "), "admin")
        self.assertEqual(auth.normalize_username("MIXED.CaSe"), "mixed.case")

    def test_make_temp_password_satisfies_policy(self):
        # Run a handful to confirm randomness doesn't sneak past the policy.
        for _ in range(20):
            pw = auth.make_temp_password(14)
            ok, _ = auth.assess_password_strength(pw)
            self.assertTrue(ok, pw)


class TestAuthFlow(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.user = auth.create_user(
            username="testuser",
            password="StrongPass123!",
            full_name="Test User",
            role="operator",
        )

    def test_user_creation_emits_provisioning_uri(self):
        self.assertIn("otpauth://", self.user["provisioning_uri"])

    def test_authenticate_password_ok(self):
        u = auth.authenticate_password("testuser", "StrongPass123!")
        self.assertIsNotNone(u)
        self.assertEqual(u["username"], "testuser")

    def test_authenticate_password_wrong(self):
        self.assertIsNone(auth.authenticate_password("testuser", "wrong-pass"))

    def test_authenticate_password_unknown_user(self):
        self.assertIsNone(auth.authenticate_password("nobody", "whatever"))

    def test_lockout_triggers_then_unlocks_with_admin(self):
        for _ in range(5):
            self.assertIsNone(auth.authenticate_password("testuser", "wrong"))
        # Should now be locked even with correct password.
        self.assertIsNone(
            auth.authenticate_password("testuser", "StrongPass123!")
        )
        # Admin unlock clears it.
        auth.unlock_user(int(self.user["id"]), actor="admin")
        u = auth.authenticate_password("testuser", "StrongPass123!")
        self.assertIsNotNone(u)


class TestAdminResetForcesChange(unittest.TestCase):
    def test_reset_sets_must_change(self):
        user = auth.create_user(
            username="resetme",
            password="StrongPass123!",
            full_name="Reset Me",
            role="operator",
        )
        auth.admin_reset_password(
            int(user["id"]), "NewTemp123!", actor="admin"
        )
        full = db.get_auth_user_by_username("resetme")
        self.assertEqual(int(full["must_change_password"]), 1)


class TestSelfChangePassword(unittest.TestCase):
    def test_change_own_password(self):
        user = auth.create_user(
            username="changeme",
            password="OriginalPass1!",
            full_name="Change Me",
            role="operator",
        )
        auth.change_own_password(
            int(user["id"]), "OriginalPass1!", "NewerPass2!"
        )
        self.assertIsNone(
            auth.authenticate_password("changeme", "OriginalPass1!")
        )
        self.assertIsNotNone(
            auth.authenticate_password("changeme", "NewerPass2!")
        )

    def test_same_password_rejected(self):
        user = auth.create_user(
            username="samepw",
            password="SamePass123!",
            full_name="Same Pw",
            role="operator",
        )
        with self.assertRaises(ValueError):
            auth.change_own_password(
                int(user["id"]), "SamePass123!", "SamePass123!"
            )


# ---------------------------------------------------------------------------
# Database.
# ---------------------------------------------------------------------------


class TestDatabase(unittest.TestCase):
    def test_dropdown_values_empty_on_fresh_db(self):
        # Some other tests inserted users / parties — only assert vehicles
        # dropdown shape (list, possibly empty).
        vals = db.dropdown_values()
        self.assertIn("parties", vals)
        self.assertIn("vehicles", vals)
        self.assertIn("transporters", vals)
        self.assertIn("purchase_orders", vals)

    def test_invoice_exists_unknown(self):
        self.assertFalse(db.invoice_exists("GT/NEVERSEEN"))


class TestRstAutoIncrement(unittest.TestCase):
    """Regression test for the V8 SQLite-date() bug (now fixed structurally)."""

    def setUp(self):
        self.party_id = db.upsert_party({
            "company_name": f"RST PARTY {time.time()}",
            "short_name": "RP",
            "address": "PLOT|ANKLESHWAR",
            "gstin": f"24RST{int(time.time())%99999:05d}D1ZX",
            "place": "ANKLESHWAR",
            "state": "GUJARAT",
            "state_code": "24",
        })
        self.vehicle_id = db.upsert_vehicle(f"GJ-99-AA-{int(time.time())%9999:04d}")
        self.transporter_id = db.upsert_transporter("RST TRANSPORTER")

    def _insert_tx(self, invoice_no, tare_dt, rst):
        return db.insert_transaction({
            "invoice_no": invoice_no,
            "invoice_date": tare_dt.strftime("%Y-%m-%d"),
            "challan_no": "RGTST",
            "rst_no": rst,
            "party_id": self.party_id,
            "vehicle_id": self.vehicle_id,
            "transporter_id": self.transporter_id,
            "po_id": None,
            "gross_weight_kg": 35000,
            "tare_weight_kg": 17000,
            "net_weight_kg": 18000,
            "gross_datetime": tare_dt.strftime("%Y-%m-%d %H:%M:%S"),
            "tare_datetime": tare_dt.strftime("%Y-%m-%d %H:%M:%S"),
            "dc_date": tare_dt.strftime("%Y-%m-%d"),
            "dc_time": tare_dt.strftime("%H:%M"),
            "rate_per_kg": "305",
            "gst_percent": "18",
            "taxable_value": "1.00",
            "cgst_amount": "0.09",
            "sgst_amount": "0.09",
            "igst_amount": "0.00",
            "grand_total": "1.18",
            "output_checklist_pdf": None,
            "output_wt_pdf": None,
            "output_dc_pdf": None,
            "output_invoice_pdf": None,
            "output_coa_pdf": None,
            "output_packet_pdf": None,
            "output_eway_bill_file": None,
            "coa_mfg_date": tare_dt.strftime("%Y-%m-%d"),
            "coa_batch_no": tare_dt.strftime("%Y/%m/%d"),
            "coa_chlorine_result": "50 PPM",
            "coa_nvm_result": "100 PPM",
            "coa_moisture_result": "25 PPM",
            "coa_iron_result": "2 PPM",
            "created_by": "rst-test",
        })

    def test_iso_lookup_works(self):
        ts = int(time.time())
        self._insert_tx(f"GT/RST{ts}A", datetime(2026, 1, 12, 17, 31), 40000)
        last = db.last_transaction_before_or_on("2026-01-13")
        self.assertIsNotNone(last)
        self.assertEqual(int(last["rst_no"]), 40000)

    def test_next_day_increments_in_band(self):
        ts = int(time.time())
        self._insert_tx(f"GT/RST{ts}B", datetime(2026, 2, 1, 17, 0), 41000)
        next_rst = logic.generate_or_validate_rst(
            datetime(2026, 2, 2, 17, 0), None
        )
        delta = next_rst - 41000
        self.assertTrue(
            42 <= delta <= 56,
            f"RST delta should be 49+/-7 for a 1-day gap; got {delta}",
        )


class TestAuditTable(unittest.TestCase):
    def test_write_and_query(self):
        db.write_audit_event(
            "test_event_xyz", "tester", {"x": 1, "y": "two"}
        )
        rows = db.query_audit_events(event_like="test_event_xyz")
        self.assertGreaterEqual(len(rows), 1)
        self.assertEqual(rows[0]["event"], "test_event_xyz")


# ---------------------------------------------------------------------------
# Pydantic validation.
# ---------------------------------------------------------------------------


class TestPydanticValidation(unittest.TestCase):
    def _valid_payload(self) -> dict:
        return {
            "invoice_no": "GT/001030",
            "invoice_date": "12/01/2026",
            "vehicle_no": "GJ-12-BZ-6369",
            "gross_weight_kg": 35690,
            "tare_weight_kg": 17590,
            "tare_datetime": "12/01/2026 17:31",
            "company_name": "TEST CO",
            "company_address": "PLOT|ANKLESHWAR",
            "company_gstin": "24AAACG8436D1ZW",
            "company_place": "ANKLESHWAR",
            "company_state": "GUJARAT",
            "company_state_code": "24",
            "rate_per_kg": "305",
            "transporter": "SHREE KARNI",
        }

    def test_valid_passes(self):
        ti = TransactionInput.model_validate(self._valid_payload())
        self.assertEqual(ti.gross_minus_tare(), 18100)

    def test_invalid_gstin(self):
        p = self._valid_payload()
        p["company_gstin"] = "NOPE"
        with self.assertRaises(ValidationError):
            TransactionInput.model_validate(p)

    def test_invalid_invoice_prefix(self):
        p = self._valid_payload()
        p["invoice_no"] = "INV/123"
        with self.assertRaises(ValidationError):
            TransactionInput.model_validate(p)

    def test_invalid_date(self):
        p = self._valid_payload()
        p["invoice_date"] = "not-a-date"
        with self.assertRaises(ValidationError):
            TransactionInput.model_validate(p)

    def test_invalid_gst_percent(self):
        p = self._valid_payload()
        p["gst_percent"] = "200"
        with self.assertRaises(ValidationError):
            TransactionInput.model_validate(p)

    def test_invalid_state_code(self):
        p = self._valid_payload()
        p["company_state_code"] = "ZZ"
        with self.assertRaises(ValidationError):
            TransactionInput.model_validate(p)

    def test_state_code_padded(self):
        p = self._valid_payload()
        p["company_state_code"] = "7"
        ti = TransactionInput.model_validate(p)
        self.assertEqual(ti.company_state_code, "07")


class TestGstAmounts(unittest.TestCase):
    def test_negative_rejected(self):
        with self.assertRaises(ValueError):
            logic.compute_invoice_amounts(1000, "305", "-5", "24")

    def test_above_50_rejected(self):
        with self.assertRaises(ValueError):
            logic.compute_invoice_amounts(1000, "305", "60", "24")

    def test_18pct_intra_state(self):
        a = logic.compute_invoice_amounts(100, "10", "18", "24")
        self.assertEqual(a["taxable"], Decimal("1000.00"))
        self.assertEqual(a["cgst"], Decimal("90.00"))
        self.assertEqual(a["sgst"], Decimal("90.00"))
        self.assertEqual(a["igst"], Decimal("0.00"))

    def test_18pct_inter_state(self):
        a = logic.compute_invoice_amounts(100, "10", "18", "27")
        self.assertEqual(a["cgst"], Decimal("0"))
        self.assertEqual(a["sgst"], Decimal("0"))
        self.assertEqual(a["igst"], Decimal("180.00"))


if __name__ == "__main__":  # pragma: no cover
    unittest.main(verbosity=2)


class TestEwayBillInPacket(unittest.TestCase):
    """Regression: ensure the e-way bill PDF is merged into the dispatch packet.

    Bug history: V9.1 forgot to pass eway_bill_file from service.generate_transaction
    into pdf_generator.generate_all, so the e-way bill silently disappeared from
    every dispatch packet despite being selected in the UI.  This test renders
    the full pipeline with an e-way bill stub PDF and asserts the page count of
    the merged packet INCREASES by 1 when an e-way bill is supplied.
    """

    def setUp(self):
        import tempfile
        import fitz
        from transaction_docs import config as cfg
        from transaction_docs import database as db
        from transaction_docs import pdf_generator as pg
        from transaction_docs import crypto
        from pathlib import Path

        # Capture originals so tearDown can restore them — without this,
        # later tests pick up our tmp DB_PATH and fail with "no such table".
        self._orig = {
            "cfg.OUTPUT_DIR":      cfg.OUTPUT_DIR,
            "cfg.EWAY_BILL_ROOT":  cfg.EWAY_BILL_ROOT,
            "cfg.DB_PATH":         cfg.DB_PATH,
            "cfg.SECRETS_DIR":     cfg.SECRETS_DIR,
            "cfg.MASTER_KEY_PATH": cfg.MASTER_KEY_PATH,
            "pg.OUTPUT_DIR":       pg.OUTPUT_DIR,
            "db.DB_PATH":          db.DB_PATH,
            "crypto.MASTER_KEY_PATH": crypto.MASTER_KEY_PATH,
            "crypto.SECRETS_DIR":     crypto.SECRETS_DIR,
        }

        self.tmp = Path(tempfile.mkdtemp())
        cfg.OUTPUT_DIR     = self.tmp / "output";  cfg.OUTPUT_DIR.mkdir()
        cfg.EWAY_BILL_ROOT = self.tmp / "mir";     cfg.EWAY_BILL_ROOT.mkdir()
        cfg.DB_PATH        = self.tmp / "test.db"
        cfg.SECRETS_DIR    = self.tmp / "secrets"
        cfg.MASTER_KEY_PATH = cfg.SECRETS_DIR / "master.key"

        pg.OUTPUT_DIR       = cfg.OUTPUT_DIR
        db.DB_PATH          = cfg.DB_PATH
        crypto.MASTER_KEY_PATH = cfg.MASTER_KEY_PATH
        crypto.SECRETS_DIR     = cfg.SECRETS_DIR
        crypto.reset_cache_for_tests()
        db.init_db(seed=False)
        # E-way path validation now reads db.get_eway_folder(); point it at
        # the temp MIR folder so the stubbed e-way PDF is accepted.
        db.set_eway_folder(str(cfg.EWAY_BILL_ROOT), actor="test")

        # Stub eway bill PDF
        self.eway = cfg.EWAY_BILL_ROOT / "test_eway.pdf"
        doc = fitz.open()
        page = doc.new_page()
        page.insert_text((72, 72), "FAKE E-WAY BILL")
        doc.save(self.eway); doc.close()

    def tearDown(self):
        import shutil
        from transaction_docs import config as cfg
        from transaction_docs import database as db
        from transaction_docs import pdf_generator as pg
        from transaction_docs import crypto
        # Restore every module-level attribute we touched
        cfg.OUTPUT_DIR        = self._orig["cfg.OUTPUT_DIR"]
        cfg.EWAY_BILL_ROOT    = self._orig["cfg.EWAY_BILL_ROOT"]
        cfg.DB_PATH           = self._orig["cfg.DB_PATH"]
        cfg.SECRETS_DIR       = self._orig["cfg.SECRETS_DIR"]
        cfg.MASTER_KEY_PATH   = self._orig["cfg.MASTER_KEY_PATH"]
        pg.OUTPUT_DIR         = self._orig["pg.OUTPUT_DIR"]
        db.DB_PATH            = self._orig["db.DB_PATH"]
        crypto.MASTER_KEY_PATH = self._orig["crypto.MASTER_KEY_PATH"]
        crypto.SECRETS_DIR     = self._orig["crypto.SECRETS_DIR"]
        crypto.reset_cache_for_tests()
        shutil.rmtree(self.tmp, ignore_errors=True)

    def test_eway_bill_is_merged_into_packet(self):
        import json
        import fitz
        from transaction_docs.service import generate_transaction
        with open("sample_inputs/full_transaction_input.json") as f:
            data = json.load(f)

        # 1. No eway bill — measure baseline page count
        data1 = dict(data, eway_bill_file="", invoice_no="GT/090001")
        r1 = generate_transaction(data1, actor="test")
        with fitz.open(r1["outputs"]["package"]) as pkt1:
            base_pages = pkt1.page_count
        self.assertGreater(base_pages, 0)

        # 2. With eway bill — packet must have at least 1 MORE page
        data2 = dict(data, eway_bill_file=str(self.eway), invoice_no="GT/090002")
        r2 = generate_transaction(data2, actor="test")
        with fitz.open(r2["outputs"]["package"]) as pkt2:
            with_eway_pages = pkt2.page_count

        self.assertEqual(
            with_eway_pages, base_pages + 1,
            f"E-way bill should add exactly 1 page to the packet "
            f"(baseline={base_pages}, with_eway={with_eway_pages})",
        )

    def test_eway_bill_non_pdf_rejected(self):
        """If someone tries to pass a non-PDF eway bill, fail loudly not silently."""
        import json
        from transaction_docs.service import generate_transaction
        bad = self.tmp / "mir" / "not_a_pdf.html"
        bad.write_text("<html>fake eway bill</html>")
        with open("sample_inputs/full_transaction_input.json") as f:
            data = json.load(f)
        data = dict(data, eway_bill_file=str(bad), invoice_no="GT/090003")
        with self.assertRaisesRegex(ValueError, "PDF"):
            generate_transaction(data, actor="test")


class TestScanEffect(unittest.TestCase):
    """Verify the scanned-look effect on the dispatch packet."""

    def setUp(self):
        import tempfile
        import fitz
        from pathlib import Path
        self.tmp = Path(tempfile.mkdtemp())

        # Build a 3-page vector source PDF
        self.src = self.tmp / "vector.pdf"
        doc = fitz.open()
        for i in range(3):
            p = doc.new_page()
            p.insert_text((72, 72), f"Page {i+1} TEST CONTENT", fontsize=14)
        doc.save(self.src); doc.close()

    def tearDown(self):
        import shutil
        shutil.rmtree(self.tmp, ignore_errors=True)

    def test_scan_effect_produces_rasterized_output(self):
        import fitz
        from transaction_docs.scan_effect import apply_scan_effect
        out = self.tmp / "scanned.pdf"
        apply_scan_effect(self.src, out, dpi=150, seed=42)

        # File exists and is non-empty
        self.assertTrue(out.is_file())
        self.assertGreater(out.stat().st_size, 1000)

        # Same number of pages
        with fitz.open(out) as d:
            self.assertEqual(d.page_count, 3)
            # No extractable text (it's rasterized)
            for page in d:
                self.assertEqual(page.get_text().strip(), "")
            # Each page has exactly 1 image (the rasterization)
            for page in d:
                self.assertEqual(len(page.get_images(full=True)), 1)

    def test_scan_effect_param_validation(self):
        from transaction_docs.scan_effect import apply_scan_effect
        out = self.tmp / "x.pdf"
        with self.assertRaises(ValueError):
            apply_scan_effect(self.src, out, dpi=50)        # too low
        with self.assertRaises(ValueError):
            apply_scan_effect(self.src, out, dpi=900)       # too high
        with self.assertRaises(ValueError):
            apply_scan_effect(self.src, out, max_rotation_deg=10)
        with self.assertRaises(ValueError):
            apply_scan_effect(self.src, out, jpeg_quality=20)
        with self.assertRaises(FileNotFoundError):
            apply_scan_effect(self.tmp / "missing.pdf", out)

    def test_scan_effect_seed_is_reproducible(self):
        """Same seed → same pixel content (PDF wrappers may differ in metadata)."""
        import hashlib
        import fitz
        from transaction_docs.scan_effect import apply_scan_effect
        a = self.tmp / "a.pdf"; b = self.tmp / "b.pdf"
        apply_scan_effect(self.src, a, dpi=150, seed=99)
        apply_scan_effect(self.src, b, dpi=150, seed=99)

        # Compare the embedded JPEG image bytes per page — these are what the
        # seed actually controls (rotation + pixel content). The PDF container
        # itself has timestamps and object IDs that legitimately vary.
        def page_image_hashes(p):
            hashes = []
            with fitz.open(p) as d:
                for page in d:
                    for img in page.get_images(full=True):
                        xref = img[0]
                        img_bytes = d.extract_image(xref)["image"]
                        hashes.append(hashlib.sha256(img_bytes).hexdigest())
            return hashes

        self.assertEqual(
            page_image_hashes(a), page_image_hashes(b),
            "Same seed must produce identical per-page pixel content",
        )



class TestContactsAndAppConfig(unittest.TestCase):
    """V9.3+ contacts + encrypted app_config."""

    def setUp(self):
        import tempfile
        from pathlib import Path
        from transaction_docs import config as cfg, database as db, crypto
        self._orig = {
            "cfg.DB_PATH": cfg.DB_PATH,
            "cfg.SECRETS_DIR": cfg.SECRETS_DIR,
            "cfg.MASTER_KEY_PATH": cfg.MASTER_KEY_PATH,
            "db.DB_PATH": db.DB_PATH,
            "crypto.MASTER_KEY_PATH": crypto.MASTER_KEY_PATH,
            "crypto.SECRETS_DIR":     crypto.SECRETS_DIR,
        }
        self.tmp = Path(tempfile.mkdtemp())
        cfg.DB_PATH         = self.tmp / "t.db"
        cfg.SECRETS_DIR     = self.tmp / "secrets"
        cfg.MASTER_KEY_PATH = cfg.SECRETS_DIR / "master.key"
        db.DB_PATH = cfg.DB_PATH
        crypto.MASTER_KEY_PATH = cfg.MASTER_KEY_PATH
        crypto.SECRETS_DIR     = cfg.SECRETS_DIR
        crypto.reset_cache_for_tests()
        db.init_db(seed=False)

    def tearDown(self):
        import shutil
        from transaction_docs import config as cfg, database as db, crypto
        cfg.DB_PATH         = self._orig["cfg.DB_PATH"]
        cfg.SECRETS_DIR     = self._orig["cfg.SECRETS_DIR"]
        cfg.MASTER_KEY_PATH = self._orig["cfg.MASTER_KEY_PATH"]
        db.DB_PATH = self._orig["db.DB_PATH"]
        crypto.MASTER_KEY_PATH = self._orig["crypto.MASTER_KEY_PATH"]
        crypto.SECRETS_DIR     = self._orig["crypto.SECRETS_DIR"]
        crypto.reset_cache_for_tests()
        shutil.rmtree(self.tmp, ignore_errors=True)

    def test_contact_crud(self):
        from transaction_docs import database as db
        i = db.upsert_contact(name="Test", email="t@example.com", company="Co")
        self.assertEqual(len(db.list_contacts()), 1)
        # Update by email (case-insensitive)
        db.upsert_contact(name="Test New", email="T@example.com")
        self.assertEqual(db.get_contact(i)["name"], "Test New")
        # Disable / re-enable
        db.set_contact_active(i, False)
        self.assertEqual(len(db.list_contacts(active_only=True)), 0)
        self.assertEqual(len(db.list_contacts(active_only=False)), 1)
        db.set_contact_active(i, True)
        self.assertEqual(len(db.list_contacts(active_only=True)), 1)
        # Delete
        db.delete_contact(i)
        self.assertEqual(len(db.list_contacts(active_only=False)), 0)

    def test_contact_validation(self):
        from transaction_docs import database as db
        with self.assertRaises(ValueError):
            db.upsert_contact(name="", email="x@y.com")
        with self.assertRaises(ValueError):
            db.upsert_contact(name="X", email="")

    def test_app_config_encryption_roundtrip(self):
        import sqlite3
        from transaction_docs import database as db, config as cfg
        db.set_app_config("smtp.password", "App$ecret123!", encrypted=True, actor="admin")
        # Plaintext readback works
        self.assertEqual(db.get_app_config("smtp.password", encrypted=True),
                         "App$ecret123!")
        # Raw DB shows ENCRYPTED only (value column NULL)
        con = sqlite3.connect(cfg.DB_PATH)
        row = con.execute(
            "SELECT value, value_encrypted FROM app_config WHERE key='smtp.password'"
        ).fetchone()
        self.assertIsNone(row[0])
        self.assertTrue(row[1].startswith("v2:"),
                        "Encrypted column must use AES-256-GCM (v2: prefix)")

    def test_app_config_plaintext_keys(self):
        from transaction_docs import database as db
        db.set_app_config("smtp.host", "smtp.gmail.com", encrypted=False, actor="x")
        self.assertEqual(db.get_app_config("smtp.host"), "smtp.gmail.com")


class TestEmailSender(unittest.TestCase):
    """Test the SMTP send module against a real local mock server.

    Requires the dev-only `aiosmtpd` package.  On a production server (which
    only installs requirements.txt, not requirements-dev.txt) these tests are
    skipped rather than failing -- the email feature itself uses only stdlib
    smtplib and needs no extra packages at runtime.
    """

    @classmethod
    def setUpClass(cls):
        try:
            import aiosmtpd.controller  # noqa: F401
        except ImportError:
            raise unittest.SkipTest(
                "aiosmtpd not installed (dev-only). "
                "Install with: pip install -r requirements-dev.txt"
            )

    def setUp(self):
        import socket
        from aiosmtpd.controller import Controller
        self._captured = []

        # Find a free port (aiosmtpd Controller with port=0 has a self-probe bug)
        with socket.socket() as s:
            s.bind(("127.0.0.1", 0))
            self.port = s.getsockname()[1]

        class _H:
            captured = self._captured
            async def handle_DATA(self, server, session, envelope):
                self.captured.append({
                    "mail_from": envelope.mail_from,
                    "rcpt_tos":  list(envelope.rcpt_tos),
                    "data":      envelope.content,
                })
                return "250 OK"

        self.ctrl = Controller(_H(), hostname="127.0.0.1", port=self.port)
        self.ctrl.start()

    def tearDown(self):
        self.ctrl.stop()

    def test_send_with_pdf_attachment(self):
        import tempfile
        import fitz
        from pathlib import Path
        from transaction_docs.email_sender import send_email
        tmp = Path(tempfile.mkdtemp())
        pdf = tmp / "DISPATCH.pdf"
        d = fitz.open()
        d.new_page()
        d.save(pdf)
        d.close()

        meta = send_email(
            smtp_host="127.0.0.1", smtp_port=self.port,
            smtp_user="", smtp_password="",
            smtp_mode="none",
            from_addr="from@x.com",
            to_addrs=["a@b.com", "c@d.com"],
            bcc_addrs=["bcc@hidden.com"],
            subject="Test", body_text="hello",
            attachments=[pdf],
        )
        self.assertEqual(len(self._captured), 1)
        msg = self._captured[0]
        # BCC in envelope but NOT in headers
        self.assertIn("bcc@hidden.com", msg["rcpt_tos"])
        data = msg["data"].decode("utf-8", "ignore")
        self.assertNotIn("bcc@hidden.com", data)
        self.assertIn("Subject: Test", data)
        self.assertEqual(meta["att_bytes"], pdf.stat().st_size)

    def test_validation_rejects_bad_input(self):
        from transaction_docs.email_sender import send_email, EmailError
        with self.assertRaises(EmailError):
            send_email(
                smtp_host="x", smtp_port=25,
                smtp_user="", smtp_password="",
                from_addr="not-an-email",
                to_addrs=["a@b.com"],
                subject="s", body_text="b",
            )
        with self.assertRaises(EmailError):
            send_email(
                smtp_host="x", smtp_port=25,
                smtp_user="", smtp_password="",
                from_addr="a@b.com",
                to_addrs=["bad@@email"],
                subject="s", body_text="b",
            )
        with self.assertRaises(EmailError):
            send_email(
                smtp_host="x", smtp_port=25,
                smtp_user="", smtp_password="",
                from_addr="a@b.com",
                to_addrs=[],
                subject="s", body_text="b",
            )
        with self.assertRaises(EmailError):
            send_email(
                smtp_host="x", smtp_port=25,
                smtp_user="", smtp_password="",
                from_addr="a@b.com",
                to_addrs=["a@b.com"],
                subject="",
                body_text="b",
            )

    def test_too_many_recipients_rejected(self):
        from transaction_docs.email_sender import send_email, EmailError
        with self.assertRaises(EmailError):
            send_email(
                smtp_host="127.0.0.1", smtp_port=self.port,
                smtp_user="", smtp_password="",
                smtp_mode="none",
                from_addr="a@b.com",
                to_addrs=[f"u{i}@e.com" for i in range(25)],
                subject="s", body_text="b",
            )


class TestMasterKeyRotation(unittest.TestCase):
    """V9.4+ master key rotation — re-encrypts every v2: ciphertext atomically."""

    def setUp(self):
        import tempfile
        from pathlib import Path
        from transaction_docs import config as cfg, database as db, crypto
        self._orig = {
            "cfg.DB_PATH":            cfg.DB_PATH,
            "cfg.SECRETS_DIR":        cfg.SECRETS_DIR,
            "cfg.MASTER_KEY_PATH":    cfg.MASTER_KEY_PATH,
            "db.DB_PATH":             db.DB_PATH,
            "crypto.MASTER_KEY_PATH": crypto.MASTER_KEY_PATH,
            "crypto.SECRETS_DIR":     crypto.SECRETS_DIR,
        }
        self.tmp = Path(tempfile.mkdtemp())
        cfg.DB_PATH         = self.tmp / "t.db"
        cfg.SECRETS_DIR     = self.tmp / "secrets"
        cfg.MASTER_KEY_PATH = cfg.SECRETS_DIR / "master.key"
        db.DB_PATH             = cfg.DB_PATH
        crypto.MASTER_KEY_PATH = cfg.MASTER_KEY_PATH
        crypto.SECRETS_DIR     = cfg.SECRETS_DIR
        crypto.reset_cache_for_tests()
        db.init_db(seed=False)

    def tearDown(self):
        import shutil
        from transaction_docs import config as cfg, database as db, crypto
        cfg.DB_PATH         = self._orig["cfg.DB_PATH"]
        cfg.SECRETS_DIR     = self._orig["cfg.SECRETS_DIR"]
        cfg.MASTER_KEY_PATH = self._orig["cfg.MASTER_KEY_PATH"]
        db.DB_PATH = self._orig["db.DB_PATH"]
        crypto.MASTER_KEY_PATH = self._orig["crypto.MASTER_KEY_PATH"]
        crypto.SECRETS_DIR     = self._orig["crypto.SECRETS_DIR"]
        crypto.reset_cache_for_tests()
        shutil.rmtree(self.tmp, ignore_errors=True)

    def test_rotation_preserves_all_plaintexts(self):
        """The whole point: ciphertexts change, plaintexts don't."""
        import sqlite3
        from transaction_docs import config as cfg, database as db, crypto, auth
        import scripts.rotate_master_key as rot

        a = auth.create_user(username="alice", password="AlicePass123!",
                              full_name="Alice", role="admin")
        b = auth.create_user(username="bob",   password="BobPass99XX",
                              full_name="Bob",   role="operator")
        expected_totp = {"alice": a["totp_secret"], "bob": b["totp_secret"]}
        db.set_app_config("smtp.password", "Z0hoApp$2026",
                           encrypted=True, actor="admin")
        expected_smtp = db.get_app_config("smtp.password", encrypted=True)

        # Capture ciphertexts BEFORE
        con = sqlite3.connect(cfg.DB_PATH); con.row_factory = sqlite3.Row
        old_totp = {r["username"]: r["totp_secret_encrypted"]
                    for r in con.execute("SELECT username, totp_secret_encrypted FROM auth_users")}
        old_smtp = con.execute(
            "SELECT value_encrypted FROM app_config WHERE key='smtp.password'"
        ).fetchone()[0]
        old_key = cfg.MASTER_KEY_PATH.read_bytes()
        con.close()

        # Patch rotate script paths
        rot.config.DB_PATH         = cfg.DB_PATH
        rot.config.MASTER_KEY_PATH = cfg.MASTER_KEY_PATH
        rot.config.SECRETS_DIR     = cfg.SECRETS_DIR
        rot.crypto.MASTER_KEY_PATH = cfg.MASTER_KEY_PATH
        rot.crypto.SECRETS_DIR     = cfg.SECRETS_DIR

        rc = rot.main(["--confirm", "--yes"])
        self.assertEqual(rc, 0)

        # New key bytes
        crypto.reset_cache_for_tests()
        new_key = cfg.MASTER_KEY_PATH.read_bytes()
        self.assertNotEqual(new_key, old_key, "Master key was not rotated")

        # New ciphertexts
        con = sqlite3.connect(cfg.DB_PATH); con.row_factory = sqlite3.Row
        new_totp = {r["username"]: r["totp_secret_encrypted"]
                    for r in con.execute("SELECT username, totp_secret_encrypted FROM auth_users")}
        new_smtp = con.execute(
            "SELECT value_encrypted FROM app_config WHERE key='smtp.password'"
        ).fetchone()[0]
        con.close()
        for u in ("alice", "bob"):
            self.assertNotEqual(old_totp[u], new_totp[u],
                f"{u} TOTP ciphertext unchanged — rotation didn't run")
        self.assertNotEqual(old_smtp, new_smtp)

        # Plaintexts still decrypt correctly with the NEW key
        got_smtp = db.get_app_config("smtp.password", encrypted=True)
        self.assertEqual(got_smtp, expected_smtp,
            "SMTP plaintext changed across rotation!")
        for u, plain in expected_totp.items():
            con = sqlite3.connect(cfg.DB_PATH); con.row_factory = sqlite3.Row
            row = con.execute(
                "SELECT totp_secret_encrypted FROM auth_users WHERE username = ?",
                (u,)
            ).fetchone()
            con.close()
            got = crypto.decrypt_str(row["totp_secret_encrypted"])
            self.assertEqual(got, plain, f"{u} TOTP plaintext changed!")

        # Backups exist
        self.assertEqual(len(list(cfg.SECRETS_DIR.glob("master.key.OLD-*"))), 1)
        self.assertEqual(len(list(cfg.DB_PATH.parent.glob("t.db.preROT-*"))),    1)

    def test_rotation_dry_run_does_nothing(self):
        """Without --confirm, the script must be a no-op."""
        from transaction_docs import config as cfg, database as db, auth
        import scripts.rotate_master_key as rot

        a = auth.create_user(username="alice", password="AlicePass123!",
                              full_name="Alice", role="admin")
        db.set_app_config("smtp.password", "Z0hoApp$2026",
                           encrypted=True, actor="admin")
        old_key = cfg.MASTER_KEY_PATH.read_bytes()

        rot.config.DB_PATH         = cfg.DB_PATH
        rot.config.MASTER_KEY_PATH = cfg.MASTER_KEY_PATH
        rot.config.SECRETS_DIR     = cfg.SECRETS_DIR
        rot.crypto.MASTER_KEY_PATH = cfg.MASTER_KEY_PATH
        rot.crypto.SECRETS_DIR     = cfg.SECRETS_DIR

        rc = rot.main([])   # no --confirm, no --yes
        self.assertEqual(rc, 0)
        self.assertEqual(cfg.MASTER_KEY_PATH.read_bytes(), old_key,
            "Key changed in dry run!")


class TestEmailLoggingNoSecret(unittest.TestCase):
    """The SMTP password must NEVER appear in any log file or audit payload,
    even with wire-level debug enabled."""

    @classmethod
    def setUpClass(cls):
        try:
            import aiosmtpd.controller  # noqa: F401
        except ImportError:
            raise unittest.SkipTest("aiosmtpd not installed (dev-only)")

    def setUp(self):
        import socket
        import tempfile
        from pathlib import Path
        from aiosmtpd.controller import Controller
        from aiosmtpd.handlers import Message  # noqa: F401

        # Redirect LOG_DIR to a temp dir and rebuild logging into it
        import logging
        from transaction_docs import config as cfg
        self.tmp = Path(tempfile.mkdtemp())
        self._orig_logdir = cfg.LOG_DIR
        cfg.LOG_DIR = self.tmp / "logs"
        cfg.LOG_DIR.mkdir(parents=True)

        # Tear down existing handlers so setup_logging rebuilds into temp dir
        import transaction_docs.logging_config as lc
        lc.LOG_DIR = cfg.LOG_DIR
        root = logging.getLogger()
        self._saved_handlers = root.handlers[:]
        root.handlers = []
        el = logging.getLogger("transaction_docs.email_sender")
        self._saved_email_handlers = el.handlers[:]
        el.handlers = []
        lc.setup_logging()

        # Mock SMTP server that REQUIRES auth so login() actually runs
        with socket.socket() as s:
            s.bind(("127.0.0.1", 0))
            self.port = s.getsockname()[1]

        from aiosmtpd.smtp import AuthResult

        def authenticator(server, session, envelope, mechanism, auth_data):
            return AuthResult(success=True)

        class _H:
            async def handle_DATA(self, server, session, envelope):
                return "250 OK"

        # Enable AUTH over the (plaintext) mock by allowing insecure auth
        self.ctrl = Controller(
            _H(), hostname="127.0.0.1", port=self.port,
            authenticator=authenticator,
            auth_require_tls=False,
        )
        self.ctrl.start()
        self.SECRET = "SuperSecret$Password_2026_DONOTLOG"

    def tearDown(self):
        import logging
        import shutil
        from transaction_docs import config as cfg
        import transaction_docs.logging_config as lc
        self.ctrl.stop()
        # Restore logging
        root = logging.getLogger()
        for h in root.handlers[:]:
            h.close()
        root.handlers = self._saved_handlers
        el = logging.getLogger("transaction_docs.email_sender")
        for h in el.handlers[:]:
            h.close()
        el.handlers = self._saved_email_handlers
        cfg.LOG_DIR = self._orig_logdir
        lc.LOG_DIR = self._orig_logdir
        shutil.rmtree(self.tmp, ignore_errors=True)

    def _assert_secret_absent(self):
        """Scan every log file in the temp log dir for the password."""
        import base64
        for logfile in self.tmp.glob("logs/*"):
            content = logfile.read_text(encoding="utf-8", errors="replace")
            self.assertNotIn(self.SECRET, content,
                f"PLAINTEXT password leaked into {logfile.name}!")
            # Also check the base64 form (how AUTH sends it on the wire)
            b64 = base64.b64encode(self.SECRET.encode()).decode()
            self.assertNotIn(b64, content,
                f"BASE64 password leaked into {logfile.name}!")

    def test_password_absent_normal_send(self):
        import os
        import fitz
        from transaction_docs.email_sender import send_email
        os.environ.pop("CHEMX_SMTP_WIRE_DEBUG", None)
        pdf = self.tmp / "x.pdf"
        d = fitz.open()
        d.new_page()
        d.save(pdf)
        d.close()
        send_email(
            smtp_host="127.0.0.1", smtp_port=self.port,
            smtp_user="info@chemx.co.in", smtp_password=self.SECRET,
            smtp_mode="none",
            from_addr="info@chemx.co.in",
            to_addrs=["x@y.com"], subject="t", body_text="b",
            attachments=[pdf], actor="tester",
        )
        # Flush handlers
        import logging
        for h in logging.getLogger("transaction_docs.email_sender").handlers:
            h.flush()
        self._assert_secret_absent()
        # Sanity: the email.log DID capture the send stages
        email_log = (self.tmp / "logs" / "email.log").read_text()
        self.assertIn("SEND REQUESTED", email_log)
        self.assertIn("AUTH OK", email_log)
        self.assertIn("SENT OK", email_log)

    def test_password_absent_with_wire_debug(self):
        import os
        import fitz
        from transaction_docs.email_sender import send_email
        os.environ["CHEMX_SMTP_WIRE_DEBUG"] = "1"
        try:
            pdf = self.tmp / "x2.pdf"
            d = fitz.open()
            d.new_page()
            d.save(pdf)
            d.close()
            send_email(
                smtp_host="127.0.0.1", smtp_port=self.port,
                smtp_user="info@chemx.co.in", smtp_password=self.SECRET,
                smtp_mode="none",
                from_addr="info@chemx.co.in",
                to_addrs=["x@y.com"], subject="t", body_text="b",
                attachments=[pdf], actor="tester",
            )
            import logging
            for h in logging.getLogger("transaction_docs.email_sender").handlers:
                h.flush()
            # Even with the wire trace on, the password (plain OR base64) must not leak
            self._assert_secret_absent()
            # And the wire trace should contain the redaction marker
            email_log = (self.tmp / "logs" / "email.log").read_text()
            self.assertIn("redacted", email_log.lower())
        finally:
            os.environ.pop("CHEMX_SMTP_WIRE_DEBUG", None)


class TestMasterDataManagement(unittest.TestCase):
    """V9.4+ admin edit / soft-delete / restore for master data."""

    def setUp(self):
        import tempfile
        from pathlib import Path
        from transaction_docs import config as cfg, database as db, crypto
        self._orig = (cfg.DB_PATH, cfg.SECRETS_DIR, cfg.MASTER_KEY_PATH,
                      db.DB_PATH, crypto.MASTER_KEY_PATH, crypto.SECRETS_DIR)
        self.tmp = Path(tempfile.mkdtemp())
        cfg.DB_PATH = self.tmp / "t.db"
        cfg.SECRETS_DIR = self.tmp / "secrets"
        cfg.MASTER_KEY_PATH = cfg.SECRETS_DIR / "master.key"
        db.DB_PATH = cfg.DB_PATH
        crypto.MASTER_KEY_PATH = cfg.MASTER_KEY_PATH
        crypto.SECRETS_DIR = cfg.SECRETS_DIR
        crypto.reset_cache_for_tests()
        db.init_db(seed=False)

    def tearDown(self):
        import shutil
        from transaction_docs import config as cfg, database as db, crypto
        (cfg.DB_PATH, cfg.SECRETS_DIR, cfg.MASTER_KEY_PATH,
         db.DB_PATH, crypto.MASTER_KEY_PATH, crypto.SECRETS_DIR) = self._orig
        crypto.reset_cache_for_tests()
        shutil.rmtree(self.tmp, ignore_errors=True)

    def test_party_edit_and_softdelete_restore(self):
        from transaction_docs import database as db
        pid = db.upsert_party({"company_name":"A Co","short_name":"A","address":"X",
            "gstin":"24ABCDE1234F1Z5","place":"Rajkot","state":"Gujarat","state_code":"24"})
        db.update_party(pid, {"company_name":"A Corp","short_name":"AC","address":"Y",
            "gstin":"24ABCDE1234F1Z5","place":"Rajkot","state":"Gujarat","state_code":"24"})
        self.assertEqual(db.get_party_by_id(pid)["company_name"], "A CORP")
        # soft-delete hides from default list
        db.set_party_active(pid, False)
        self.assertEqual(len(db.all_parties()), 0)
        self.assertEqual(len(db.all_parties(include_inactive=True)), 1)
        # restore
        db.set_party_active(pid, True)
        self.assertEqual(len(db.all_parties()), 1)

    def test_party_gstin_change_uniqueness(self):
        from transaction_docs import database as db
        p1 = db.upsert_party({"company_name":"A","short_name":"A","address":"X",
            "gstin":"24AAAAA1111A1Z1","place":"R","state":"Gujarat","state_code":"24"})
        db.upsert_party({"company_name":"B","short_name":"B","address":"X",
            "gstin":"24BBBBB2222B1Z2","place":"R","state":"Gujarat","state_code":"24"})
        with self.assertRaises(ValueError):
            db.update_party(p1, {"company_name":"A","short_name":"A","address":"X",
                "gstin":"24BBBBB2222B1Z2","place":"R","state":"Gujarat","state_code":"24"})

    def test_vehicle_transporter_po_lifecycle(self):
        from transaction_docs import database as db
        vid = db.upsert_vehicle("GJ12AB1234")
        db.update_vehicle(vid, "GJ-12-AB-1234")
        self.assertEqual(db.all_vehicles()[0]["vehicle_no"], "GJ-12-AB-1234")
        db.set_vehicle_active(vid, False)
        self.assertEqual(len(db.all_vehicles()), 0)

        tid = db.upsert_transporter("Karni")
        db.update_transporter(tid, "KARNI LOGISTICS")
        self.assertEqual(db.all_transporters()[0]["name"], "KARNI LOGISTICS")
        db.set_transporter_active(tid, False)
        self.assertEqual(len(db.all_transporters()), 0)

        pid = db.upsert_party({"company_name":"A","short_name":"A","address":"X",
            "gstin":"24AAAAA1111A1Z1","place":"R","state":"Gujarat","state_code":"24"})
        poid = db.upsert_po(pid, "PO1", "2026-01-06")
        db.update_po(poid, "PO1-REV", "2026-01-07")
        self.assertEqual(db.all_purchase_orders()[0]["po_number"], "PO1-REV")
        db.set_po_active(poid, False)
        self.assertEqual(len(db.all_purchase_orders()), 0)
        self.assertEqual(len(db.all_purchase_orders(include_inactive=True)), 1)

    def test_migration_adds_is_active_to_old_db(self):
        import sqlite3
        from transaction_docs import database as db
        old = self.tmp / "old.db"
        con = sqlite3.connect(old)
        con.executescript("""
        CREATE TABLE parties (id INTEGER PRIMARY KEY AUTOINCREMENT, company_name TEXT NOT NULL,
          short_name TEXT, address TEXT NOT NULL, gstin TEXT NOT NULL UNIQUE, place TEXT NOT NULL,
          state TEXT NOT NULL, state_code TEXT NOT NULL, created_at TEXT NOT NULL, updated_at TEXT NOT NULL);
        CREATE TABLE vehicles (id INTEGER PRIMARY KEY AUTOINCREMENT, vehicle_no TEXT NOT NULL UNIQUE, created_at TEXT NOT NULL);
        CREATE TABLE transporters (id INTEGER PRIMARY KEY AUTOINCREMENT, name TEXT NOT NULL UNIQUE, created_at TEXT NOT NULL);
        CREATE TABLE purchase_orders (id INTEGER PRIMARY KEY AUTOINCREMENT, party_id INTEGER NOT NULL,
          po_number TEXT NOT NULL, po_date TEXT NOT NULL, created_at TEXT NOT NULL, updated_at TEXT NOT NULL);
        INSERT INTO parties VALUES (1,'OLD','O','A','24OLD1234567Z1Z','R','Gujarat','24','x','x');
        """)
        con.commit()
        con.close()
        _saved = db.DB_PATH
        db.DB_PATH = old
        try:
            db.init_db(seed=False)
            con = sqlite3.connect(old)
            cols = {r[1] for r in con.execute("PRAGMA table_info(parties)")}
            val = con.execute("SELECT is_active FROM parties WHERE id=1").fetchone()[0]
            con.close()
            self.assertIn("is_active", cols)
            self.assertEqual(val, 1)
        finally:
            db.DB_PATH = _saved


class TestEwayFolderConfig(unittest.TestCase):
    """E-way bill folder: FY default + admin override + validation honors it."""

    def setUp(self):
        import tempfile
        from pathlib import Path
        from transaction_docs import config as cfg, database as db, crypto
        self._orig = (cfg.DB_PATH, cfg.SECRETS_DIR, cfg.MASTER_KEY_PATH,
                      db.DB_PATH, crypto.MASTER_KEY_PATH, crypto.SECRETS_DIR)
        self.tmp = Path(tempfile.mkdtemp())
        cfg.DB_PATH = self.tmp / "t.db"
        cfg.SECRETS_DIR = self.tmp / "secrets"
        cfg.MASTER_KEY_PATH = cfg.SECRETS_DIR / "master.key"
        db.DB_PATH = cfg.DB_PATH
        crypto.MASTER_KEY_PATH = cfg.MASTER_KEY_PATH
        crypto.SECRETS_DIR = cfg.SECRETS_DIR
        crypto.reset_cache_for_tests()
        db.init_db(seed=False)

    def tearDown(self):
        import shutil
        from transaction_docs import config as cfg, database as db, crypto
        (cfg.DB_PATH, cfg.SECRETS_DIR, cfg.MASTER_KEY_PATH,
         db.DB_PATH, crypto.MASTER_KEY_PATH, crypto.SECRETS_DIR) = self._orig
        crypto.reset_cache_for_tests()
        shutil.rmtree(self.tmp, ignore_errors=True)

    def test_current_fy_format(self):
        from transaction_docs import config as cfg
        fy = cfg.current_indian_fy()
        self.assertRegex(fy, r"^\d{4}-\d{4}$")
        a, b = fy.split("-")
        self.assertEqual(int(b), int(a) + 1)

    def test_default_folder_has_seller_and_ewaybill(self):
        from transaction_docs import config as cfg
        d = str(cfg.default_eway_folder())
        self.assertIn("CHEMX SPECIALITY CHEMICALS", d)
        self.assertIn("EWAYBILL", d)
        self.assertIn(cfg.current_indian_fy(), d)

    def test_admin_override_and_reset(self):
        from transaction_docs import database as db, config as cfg
        # default first
        self.assertEqual(db.get_eway_folder(), str(cfg.EWAY_BILL_ROOT))
        # override
        custom = str(self.tmp / "custom" / "EWAYBILL")
        db.set_eway_folder(custom, actor="admin")
        self.assertEqual(db.get_eway_folder(), custom)
        # reset (empty -> default)
        db.set_eway_folder("", actor="admin")
        self.assertEqual(db.get_eway_folder(), str(cfg.EWAY_BILL_ROOT))

    def test_validation_honors_configured_folder(self):
        import fitz
        from transaction_docs import database as db, service
        folder = self.tmp / "MirReport" / "EWAYBILL"
        folder.mkdir(parents=True)
        db.set_eway_folder(str(folder), actor="admin")
        # File inside configured folder -> accepted
        pdf = folder / "EWB_1.pdf"
        d = fitz.open()
        d.new_page()
        d.save(pdf)
        d.close()
        self.assertEqual(
            service._selected_eway_bill_file({"eway_bill_file": str(pdf)}), str(pdf)
        )
        # File outside -> rejected
        outside = self.tmp / "outside.pdf"
        d = fitz.open()
        d.new_page()
        d.save(outside)
        d.close()
        with self.assertRaises(ValueError):
            service._selected_eway_bill_file({"eway_bill_file": str(outside)})


class TestSelfSignedCert(unittest.TestCase):
    """The cert generator produces a loadable cert + key with correct SANs."""

    def test_generate_and_load(self):
        import tempfile
        from pathlib import Path
        import scripts.make_self_signed_cert as mk
        tmp = Path(tempfile.mkdtemp())
        try:
            rc = mk.main(["--host", "erp2.chemx.co.in", "--ip", "103.178.154.204",
                          "--out-dir", str(tmp)])
            self.assertEqual(rc, 0)
            cert = tmp / "tls_cert.pem"
            key = tmp / "tls_key.pem"
            self.assertTrue(cert.is_file() and key.is_file())
            from cryptography import x509
            from cryptography.hazmat.primitives import serialization
            c = x509.load_pem_x509_certificate(cert.read_bytes())
            serialization.load_pem_private_key(key.read_bytes(), password=None)
            san = c.extensions.get_extension_for_class(
                x509.SubjectAlternativeName).value
            names = [g.value for g in san]
            self.assertIn("erp2.chemx.co.in", names)
        finally:
            import shutil
            shutil.rmtree(tmp, ignore_errors=True)
