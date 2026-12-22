-- Expected results of the made-up online shop, written by hand.

-- name: total
SELECT SUM(line_value), SUM(refunded_value) / NULLIF(SUM(line_value), 0) FROM wh_shop.order_lines;

-- name: refund_rate_by_category
SELECT p.category_code, SUM(l.refunded_value) / NULLIF(SUM(l.line_value), 0)
FROM wh_shop.order_lines l
LEFT JOIN wh_shop.products p ON p.sku = l.sku
GROUP BY p.category_code;

-- name: paid_back_by_reason
SELECT refund_reason, SUM(refund_value), COUNT(*) FROM wh_shop.refunds GROUP BY refund_reason;

-- name: refunds_against_lines
SELECT (SELECT SUM(refund_value) FROM wh_shop.refunds), (SELECT SUM(refunded_value) FROM wh_shop.order_lines);

-- name: categories_with_digits
SELECT DISTINCT category_code FROM wh_shop.products WHERE category_code ~ '[0-9]' ORDER BY category_code;

-- name: open_dispatch_dates
SELECT COUNT(*) FROM wh_shop.orders WHERE dispatched_on IS NULL;
