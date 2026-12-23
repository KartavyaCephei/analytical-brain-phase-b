-- Expected results of the made-up online shop for the onboarding items (task T1).
-- Written by hand from the data in data.py, never from the engine. Existing expected.sql is unchanged.
-- Item 8 (value meanings): two stored codes for "Cancelled" (C, CANC), one code (P) without a meaning.

-- name: cancelled_by_status
-- Two stored codes, one business word: the product must show one row, Cancelled = 4.
-- question: How many orders have the code C and how many have the code CANC?
SELECT status_code, COUNT(*) FROM wh_shop.shop_orders2
WHERE status_code IN ('C', 'CANC') GROUP BY status_code ORDER BY status_code;

-- name: code_without_meaning
-- question: How many orders have the status P?
SELECT COUNT(*) FROM wh_shop.shop_orders2
WHERE status_code NOT IN ('C', 'CANC', 'D');

-- name: cancelled_orders_march_2025
-- question: How many cancelled orders did we have in March 2025?
SELECT COUNT(*) FROM wh_shop.shop_orders2
WHERE status_code IN ('C', 'CANC')
  AND order_date >= DATE '2025-03-01' AND order_date < DATE '2025-04-01';

-- name: active_customers_with_cancelled_by_region
-- question: How many active customers with cancelled orders did we have in March 2025, by region?
SELECT o.region, COUNT(DISTINCT o.customer_ref)
FROM wh_shop.shop_orders2 o
WHERE o.status_code IN ('C', 'CANC')
  AND o.order_date >= DATE '2025-03-01' AND o.order_date < DATE '2025-04-01'
  AND o.customer_ref IN (
    SELECT customer_ref FROM wh_shop.shop_orders2
    WHERE order_date >= DATE '2025-03-01' AND order_date < DATE '2025-04-01'
    GROUP BY customer_ref HAVING COUNT(*) >= 2
  )
GROUP BY o.region ORDER BY o.region;

-- name: active_customers_with_cancelled_total
-- The total is a count of its own. It is not the sum of the regions (3): A1 is in both.
-- question: How many active customers with cancelled orders did we have in March 2025?
SELECT COUNT(DISTINCT o.customer_ref)
FROM wh_shop.shop_orders2 o
WHERE o.status_code IN ('C', 'CANC')
  AND o.order_date >= DATE '2025-03-01' AND o.order_date < DATE '2025-04-01'
  AND o.customer_ref IN (
    SELECT customer_ref FROM wh_shop.shop_orders2
    WHERE order_date >= DATE '2025-03-01' AND order_date < DATE '2025-04-01'
    GROUP BY customer_ref HAVING COUNT(*) >= 2
  );

-- Item 17 (date of a number): one measure dated by the order date, one by the delivery date.

-- name: orders_vs_deliveries_march
-- question: How many orders were placed versus delivered in March?
SELECT
  (SELECT COUNT(*) FROM wh_shop.shop_orders2
   WHERE order_date >= DATE '2025-03-01' AND order_date < DATE '2025-04-01'),
  (SELECT COUNT(*) FROM wh_shop.shop_orders2
   WHERE delivery_date >= DATE '2025-03-01' AND delivery_date < DATE '2025-04-01');

-- name: active_customers_march
-- question: How many active customers did we have in March 2025?
SELECT COUNT(*) FROM (
  SELECT customer_ref FROM wh_shop.shop_orders2
  WHERE order_date >= DATE '2025-03-01' AND order_date < DATE '2025-04-01'
  GROUP BY customer_ref HAVING COUNT(*) >= 2
) a;

-- Item 11 (benchmark: target per region and month). North is above its target, South below.

-- name: target_vs_order_value_march
-- question: Is the March order value above or below target per region?
SELECT t.region, SUM(o.order_value), t.target_value
FROM wh_shop.shop_orders2 o
JOIN wh_shop.shop_targets t ON t.region = o.region AND t.month = DATE '2025-03-01'
WHERE o.order_date >= DATE '2025-03-01' AND o.order_date < DATE '2025-04-01'
GROUP BY t.region, t.target_value ORDER BY t.region;
