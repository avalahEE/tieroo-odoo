from odoo import SUPERUSER_ID, api

from odoo.addons.tieroo.models import _wallet_proof, _wallet_stage


def migrate(cr, version):
    env = api.Environment(cr, SUPERUSER_ID, {})
    if _wallet_stage(env) != "production":
        return
    for company in env["res.company"].search([("wallet_api_key", "!=", False), ("wallet_key_db", "=", False)]):
        company.write({"wallet_key_proof": company.wallet_key_proof or _wallet_proof(company.wallet_api_key),
                       "wallet_key_db": company._wallet_db_uuid()})
