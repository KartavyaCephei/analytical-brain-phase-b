-- Expected results of the made-up multi-country business, written by hand. Amounts are never added across
-- currencies.

-- name: total
SELECT COUNT(*) FROM wh_multi.trade_entries;

-- name: value_by_currency
SELECT currency_code, SUM(gross_amount), MIN(gross_amount), COUNT(*)
FROM wh_multi.trade_entries
GROUP BY currency_code;

-- name: currencies
SELECT DISTINCT currency_code FROM wh_multi.trade_entries WHERE currency_code IS NOT NULL ORDER BY currency_code;

-- name: blank_currency_rows
SELECT COUNT(*) FROM wh_multi.trade_entries WHERE currency_code IS NULL;

-- name: open_settlement_dates
SELECT COUNT(*) FROM wh_multi.trade_entries WHERE settled_day IS NULL;

-- name: entries_of_the_analyst_markets
SELECT market_name, COUNT(*) FROM wh_multi.trade_entries
WHERE market_name IN ('Coral Coast', 'Highmark') GROUP BY market_name;
