-- A copy of the database (an Odoo.sh staging branch, odoo-bin neutralize) must not change real customers' cards:
-- without the sync key it cannot reach Tieroo. The key's proof (wallet_key_proof) stays: with it the copy connects to
-- the same account as a test environment (Settings → Tieroo → Connect as test environment).
UPDATE res_company SET wallet_api_key = NULL, wallet_claim_token = NULL;
