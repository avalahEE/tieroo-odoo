import glob
import importlib.util
import os
from unittest.mock import patch

from odoo.exceptions import UserError
from odoo.tests import TransactionCase, tagged
from odoo.addons.tieroo.models import _wallet_api_error, _wallet_proof, _wallet_stage

from .test_tieroo import GET, POST, PUT, resp

STAGING = {"ODOO_STAGE": "staging"}


@tagged("post_install", "-at_install")
class TestTestEnvironment(TransactionCase):

    @classmethod
    def setUpClass(cls):
        super().setUpClass()
        cls.company = cls.env.company
        with patch.dict(os.environ, {"ODOO_STAGE": "production"}):
            cls.company.write({"wallet_api_url": "https://wallet.test/", "wallet_api_key": "wk_live"})
        cls.env["ir.config_parameter"].sudo().search([("key", "=", "database.is_neutralized")]).unlink()

    def test_the_stage(self):
        params = self.env["ir.config_parameter"].sudo()
        for value, stage in (("staging", "staging"), ("dev", "dev"), ("DEV", "dev"), ("production", "production"), ("prod", "production"), ("", "production")):
            with patch.dict(os.environ, {"ODOO_STAGE": value}):
                self.assertEqual(_wallet_stage(self.env), stage, value)
        with patch.dict(os.environ, {"ODOO_STAGE": ""}):
            (params.set_str if hasattr(params, "set_str") else params.set_param)("database.is_neutralized", "True")
            self.assertEqual(_wallet_stage(self.env), "staging")
            params.search([("key", "=", "database.is_neutralized")]).unlink()
            self.assertEqual(_wallet_stage(self.env), "production")

    def test_the_live_key_leaves_its_proof_and_the_copy_keeps_it(self):
        self.assertEqual(self.company.wallet_key_proof, _wallet_proof("wk_live"))
        with patch.dict(os.environ, STAGING):
            self.company.wallet_api_key = "wk_signed_up_in_staging"
        self.assertEqual(self.company.wallet_key_proof, _wallet_proof("wk_signed_up_in_staging"))
        from odoo.modules.neutralize import get_neutralization_queries
        self.env.flush_all()
        for query in get_neutralization_queries(["tieroo"]):
            self.env.cr.execute(query)
        self.env.invalidate_all()
        self.assertFalse(self.company.wallet_api_key)
        self.assertEqual(self.company.wallet_key_proof, _wallet_proof("wk_signed_up_in_staging"))

    def test_a_key_the_platform_answers_is_remembered(self):
        self.company.write({"wallet_key_db": False, "wallet_key_proof": False})
        account = {"plan": {"id": "free", "name": "Loyalty Cards 100", "cards": 100}, "status": "active", "billableCards": 0, "limit": 100}
        with patch(GET, return_value=resp(409, {"error": "test_environment"})):
            self.company._wallet_remember_key()
        self.assertFalse(self.company.wallet_key_db)
        with patch(GET, return_value=resp(200, account)):
            self.company._wallet_remember_key()
        self.assertEqual(self.company.wallet_key_db, self.company._wallet_db_uuid())
        self.assertEqual(self.company.wallet_key_proof, _wallet_proof("wk_live"))

    def test_after_the_takeover_the_copy_is_a_test_environment(self):
        taken = {"plan": {"id": "test", "name": "Test environment", "cards": 50}, "status": "active", "billableCards": 1, "limit": 50,
                 "test": {"stage": "staging", "account": "Kohvik OÜ"}}
        with patch.dict(os.environ, STAGING), patch(GET, return_value=resp(200, taken)):
            settings = self.env["res.config.settings"].create({})
            self.assertEqual((settings.wallet_test_env, settings.wallet_test_account), ("staging", "Kohvik OÜ"))
            self.company._wallet_remember_key()
        self.assertEqual(self.company.wallet_test_stage, "staging")

    def test_another_card_at_the_takeover_starts_again(self):
        self.company.write({"wallet_api_key": False, "wallet_claim_token": "t" * 43, "wallet_consent_date": "2026-12-08 08:00:00",
                            "vat": "EE123456780", "country_id": self.env.ref("base.ee").id})
        refused, started = resp(403, {"error": "card_mismatch"}), resp(200, {"url": "https://wallet.test/billing/open?t=x", "claimToken": "u" * 43})
        with patch(POST, side_effect=[refused, started]) as post:
            action = self.company._wallet_start()
        self.assertEqual([c.args[0] for c in post.call_args_list], ["https://wallet.test/onboard/v1/claim", "https://wallet.test/onboard/v1/start"])
        self.assertEqual(action["url"], "https://wallet.test/billing/open?t=x")
        self.assertEqual(self.company.wallet_claim_token, "u" * 43)

    def test_a_provisional_account_says_how_live_takes_it_over(self):
        account = {"plan": {"id": "free", "name": "Loyalty Cards 100", "cards": 100}, "status": "active", "billableCards": 2, "limit": 100,
                   "provisional": "staging"}
        with patch.dict(os.environ, STAGING), patch(GET, return_value=resp(200, account)):
            settings = self.env["res.config.settings"].create({})
            self.assertEqual((settings.wallet_provisional, settings.wallet_has_proof), ("staging", True))
        self.assertIn("card the account was made with", _wallet_api_error(self.env, 403, {"error": "card_mismatch"}))

    def test_the_update_gives_connected_companies_their_proof(self):
        path, = glob.glob(os.path.join(os.path.dirname(__file__), "..", "migrations", "*.1.1.23", "post-migrate.py"))
        spec = importlib.util.spec_from_file_location("tieroo_migrate_1_1_23", path)
        migration = importlib.util.module_from_spec(spec)
        spec.loader.exec_module(migration)
        self.company.write({"wallet_key_proof": False, "wallet_key_db": False})
        with patch.dict(os.environ, STAGING):
            migration.migrate(self.env.cr, "20.0.1.1.22")
        self.assertFalse(self.company.wallet_key_proof)
        with patch.dict(os.environ, {"ODOO_STAGE": "production"}):
            migration.migrate(self.env.cr, "20.0.1.1.22")
        self.assertEqual(self.company.wallet_key_proof, _wallet_proof("wk_live"))
        self.assertEqual(self.company.wallet_key_db, self.company._wallet_db_uuid())

    def test_a_copy_without_a_database_uuid_gets_one(self):
        self.new_database_uuid(None)
        instance = self.company._wallet_instance()
        self.assertRegex(instance, rf"^[0-9a-f-]{{36}}:{self.company.id}$")
        self.assertEqual(self.company._wallet_instance(), instance)

    def new_database_uuid(self, value):
        self.env.cr.execute("DELETE FROM ir_config_parameter WHERE key = 'database.uuid'")
        if value:
            self.env.cr.execute("INSERT INTO ir_config_parameter (key, value) VALUES ('database.uuid', %s)", [value])
        if hasattr(self.env.registry, "clear_all_caches"):
            self.env.registry.clear_all_caches()
        else:
            self.env.transaction.invalidate_ormcache("stable")

    def test_a_copy_drops_the_live_key_at_start(self):
        self.assertEqual(self.company.wallet_key_db, self.company._wallet_db_uuid())
        self.env["res.company"]._register_hook()
        self.assertEqual(self.company.wallet_api_key, "wk_live")
        self.company.wallet_key_proof = False
        self.new_database_uuid(None)
        self.env["res.company"]._register_hook()
        self.assertFalse(self.company.wallet_api_key)
        self.assertEqual(self.company.wallet_key_proof, _wallet_proof("wk_live"))

    def test_a_copy_of_a_copy_drops_its_test_key(self):
        self.company.write({"wallet_api_key": "wk_test", "wallet_test_stage": "staging", "wallet_key_proof": _wallet_proof("wk_live")})
        self.new_database_uuid("00000000-0000-4000-8000-0000000000cc")
        self.env["res.company"]._wallet_drop_copied_keys()
        self.assertFalse(self.company.wallet_api_key)
        self.assertEqual(self.company.wallet_key_proof, _wallet_proof("wk_live"))

    def test_every_call_says_the_stage(self):
        with patch.dict(os.environ, STAGING):
            self.assertEqual(self.company._wallet_headers()["X-Tieroo-Stage"], "staging")
        with patch.dict(os.environ, {"ODOO_STAGE": ""}):
            self.assertEqual(self.company._wallet_headers()["X-Tieroo-Stage"], "production")

    def copy_of_live(self):
        partner = self.env["res.partner"].create({"name": "Tester", "email": "tester@example.ee"})
        card = self.env["wallet.card"].create({"partner_id": partner.id, "url": "https://wallet.test/p/live", "apple_url": "https://wallet.test/p/live/apple"})
        self.env.cr.execute("UPDATE res_company SET wallet_api_key = NULL WHERE id = %s", [self.company.id])
        self.env.invalidate_all()
        return card

    def test_connect_as_test_environment(self):
        card = self.copy_of_live()
        answer = resp(200, {"key": "wk_test", "stage": "staging", "account": "Kohvik OÜ"})
        with patch.dict(os.environ, STAGING), patch(POST, return_value=answer) as post:
            action = self.env["res.config.settings"].create({}).action_wallet_connect_test()
        self.assertEqual(action, {"type": "ir.actions.client", "tag": "reload"})
        self.assertEqual(post.call_args.args[0], "https://wallet.test/onboard/v1/test-connect")
        self.assertEqual(post.call_args.kwargs["json"]["proof"], _wallet_proof("wk_live"))
        self.assertEqual(post.call_args.kwargs["json"]["stage"], "staging")
        self.assertEqual(post.call_args.kwargs["headers"], {"X-Tieroo-Instance": self.company._wallet_instance()})
        self.assertEqual((self.company.wallet_api_key, self.company.wallet_test_stage), ("wk_test", "staging"))
        self.assertEqual(self.company.wallet_key_proof, _wallet_proof("wk_live"))
        self.assertFalse(card.url or card.apple_url)

        test = {"plan": {"id": "test", "name": "Test environment", "cards": 50}, "status": "active", "billableCards": 3, "limit": 50,
                "canCreate": True, "levels": True, "test": {"stage": "staging", "account": "Kohvik OÜ"}}
        with patch.dict(os.environ, STAGING), patch(GET, return_value=resp(200, test)):
            settings = self.env["res.config.settings"].create({})
            self.assertEqual((settings.wallet_test_account, settings.wallet_stage, settings.wallet_cards_used), ("Kohvik OÜ", "staging", 3))
        with patch.dict(os.environ, STAGING), patch(GET, return_value=resp(401, {"error": "unauthorized"})):
            self.assertEqual(self.env["res.config.settings"].create({}).wallet_status, "replaced")

    def test_a_copy_that_kept_the_live_key_proves_with_it(self):
        self.company.wallet_key_proof = False
        with patch.dict(os.environ, STAGING), patch(GET, return_value=resp(409, {"error": "test_environment"})):
            self.assertEqual(self.env["res.config.settings"].create({}).wallet_status, "test_environment")
        with patch.dict(os.environ, STAGING), patch(POST, return_value=resp(200, {"key": "wk_test"})) as post:
            self.company._wallet_connect_test()
        self.assertEqual(post.call_args.kwargs["json"]["proof"], _wallet_proof("wk_live"))

    def test_refusals(self):
        with patch(POST) as post, self.assertRaisesRegex(UserError, "This is the live Odoo"):
            self.company._wallet_connect_test()
        post.assert_not_called()
        self.copy_of_live()
        self.company.wallet_key_proof = False
        with patch.dict(os.environ, STAGING), patch(POST) as post, self.assertRaisesRegex(UserError, "make a new copy from the live Odoo"):
            self.company._wallet_connect_test()
        post.assert_not_called()
        self.company.wallet_key_proof = _wallet_proof("wk_live")
        with patch.dict(os.environ, STAGING), patch(POST, return_value=resp(403, {"error": "not_active"})), \
                self.assertRaisesRegex(UserError, "closed or suspended"):
            self.company._wallet_connect_test()

    def test_no_card_emails_to_members_from_a_copy(self):
        program = self.env["loyalty.program"].create({"name": "Kohviklubi", "program_type": "loyalty", "wallet_card": True, "wallet_auto_send": True})
        member = self.env["res.partner"].create({"name": "Päris klient", "email": "klient@example.ee"})
        self.env["loyalty.card"].create({"program_id": program.id, "partner_id": member.id})
        program.wallet_send_after = 0
        with patch.dict(os.environ, STAGING), patch(PUT) as put:
            self.env["wallet.card"]._cron_sync()
            with self.assertRaisesRegex(UserError, "staging or dev copy"):
                program.action_wallet_send_existing()
        put.assert_not_called()
        self.assertFalse(member.wallet_card_ids)

    def test_a_full_test_environment_does_not_retry(self):
        self.company.write({"wallet_api_key": "wk_test", "wallet_test_stage": "staging"})
        people = self.env["res.partner"].create([{"name": f"Tester {i}"} for i in range(2)])
        program = self.env["loyalty.program"].create({"name": "Kohviklubi", "program_type": "loyalty", "wallet_card": True})
        self.env["loyalty.card"].create([{"program_id": program.id, "partner_id": p.id} for p in people])
        cards = self.env["wallet.card"].create([{"partner_id": p.id, "sync_needed": True} for p in people])
        full = resp(200, {"closed": [], "results": [{"ref": str(p.id), "error": "plan_limit"} for p in people]})
        with patch.dict(os.environ, STAGING), patch(PUT, return_value=full):
            cards._push(raise_errors=False)
        self.assertFalse(any(cards.mapped("sync_needed")))
        with patch.dict(os.environ, STAGING), patch(PUT, return_value=resp(402, {"error": "plan_limit"})), \
                self.assertRaisesRegex(UserError, "50 test cards"):
            cards[0]._push()
        cards[0].sync_needed = True
        with patch.dict(os.environ, STAGING), patch(PUT, return_value=resp(402, {"error": "plan_limit"})):
            cards[0]._push(raise_errors=False)
        self.assertFalse(cards[0].sync_needed)
