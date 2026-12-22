-- Expected results of the made-up bank, written by hand. A balance is the balance of the latest day that has data.

-- name: total
SELECT SUM(closing_balance) FROM wh_bank.daily_position
WHERE position_date = (SELECT MAX(position_date) FROM wh_bank.daily_position);

-- name: balance_by_product
SELECT a.product_kind, SUM(p.closing_balance)
FROM wh_bank.daily_position p
LEFT JOIN wh_bank.deposit_account a ON a.account_ref = p.account_ref
WHERE p.position_date = (SELECT MAX(position_date) FROM wh_bank.daily_position)
GROUP BY a.product_kind;

-- name: limited_total
SELECT SUM(closing_balance) FROM wh_bank.daily_position
WHERE booking_branch = 'BR-SUED'
  AND position_date = (SELECT MAX(position_date) FROM wh_bank.daily_position WHERE booking_branch = 'BR-SUED');

-- name: limited_by_branch_and_product
SELECT b.branch_label, a.product_kind, SUM(p.closing_balance)
FROM wh_bank.daily_position p
LEFT JOIN wh_bank.deposit_account a ON a.account_ref = p.account_ref
LEFT JOIN wh_bank.branch_office b ON b.branch_code = p.booking_branch
WHERE p.booking_branch = 'BR-SUED'
  AND p.position_date = (SELECT MAX(position_date) FROM wh_bank.daily_position WHERE booking_branch = 'BR-SUED')
GROUP BY b.branch_label, a.product_kind;

-- name: limited_loans_by_branch
SELECT b.branch_label, SUM(l.principal)
FROM wh_bank.loan_book l
LEFT JOIN wh_bank.branch_office b ON b.branch_code = l.booking_branch
WHERE l.booking_branch = 'BR-SUED'
GROUP BY b.branch_label;

-- name: average_loan_by_branch
SELECT b.branch_label, SUM(l.principal) / NULLIF(COUNT(l.principal), 0)
FROM wh_bank.loan_book l
LEFT JOIN wh_bank.branch_office b ON b.branch_code = l.booking_branch
GROUP BY b.branch_label;

-- name: missing_days
SELECT a.account_ref, CAST(d.day AS date)
FROM wh_bank.deposit_account a
CROSS JOIN generate_series(DATE '2025-03-10', DATE '2025-03-20', INTERVAL '1 day') AS d(day)
LEFT JOIN wh_bank.daily_position p ON p.account_ref = a.account_ref AND p.position_date = CAST(d.day AS date)
WHERE p.account_ref IS NULL
ORDER BY 1, 2;

-- name: blank_branch_rows
SELECT COUNT(*) FROM wh_bank.daily_position WHERE booking_branch IS NULL;
