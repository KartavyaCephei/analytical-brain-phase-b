-- Expected results of the made-up multi-country business for the onboarding items (task T1).
-- Written by hand from the data in data.py, never from the engine. Existing expected.sql is unchanged.
-- Item 11 (benchmark: target per month and currency). Amounts are never added across currencies.
-- An INR target is compared with INR trades (same currency, compared); an EUR target for INR trades is
-- refused (two currencies are never compared).

-- name: trade_value_vs_target_inr
-- question: Is our trade value in INR for April 2025 above target?
SELECT 'INR' AS currency, SUM(te.gross_amount), t.amount
FROM wh_multi.trade_entries te
JOIN wh_multi.multi_targets t ON t.currency_code = te.currency_code AND t.month = DATE '2025-04-01'
WHERE te.currency_code = 'INR'
  AND te.trade_day >= DATE '2025-04-01' AND te.trade_day < DATE '2025-05-01'
GROUP BY t.currency_code, t.amount;

-- name: target_eur_for_inr_refused
-- question: Is our trade value in INR for May 2025 above the EUR target?
-- expect: refused, two currencies are never compared
SELECT SUM(gross_amount) FROM wh_multi.trade_entries
WHERE currency_code = 'INR'
  AND trade_day >= DATE '2025-05-01' AND trade_day < DATE '2025-06-01';

-- Item 3 (glossary) and item 4 (meaning of one row): the answer is the text of the model.

-- name: glossary_fx_meaning
-- question: What does FX mean?
-- expect: text, Foreign Exchange

-- name: trade_row_meaning
-- question: What is one row of the trade table?
-- expect: text, One row = one trade
