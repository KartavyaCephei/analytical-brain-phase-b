-- Hand-written queries for the release conversation (task T2, part 1), company shop.
-- Written by hand from the data in data.py, never from the engine. Existing expected_items.sql is unchanged.
-- Conversation: "Active customers with cancelled orders" -> "by region" -> "below target?" ->
-- a fresh question about deliveries. Meanings are fixed by REL-1 to REL-5.

-- name: turn1
-- question: How many active customers with cancelled orders did we have in March 2025?
-- Right answer: 2 (A1, E5). The rule "active customers" (at least 2 orders in the month) is
-- evaluated on all orders of the month; the cancelled filter only selects among the active ones.
SELECT COUNT(*) AS active_customers_with_cancelled_orders
FROM (
  SELECT customer_ref
  FROM wh_shop.shop_orders2
  WHERE order_date >= DATE '2025-03-01' AND order_date < DATE '2025-04-01'
  GROUP BY customer_ref
  HAVING COUNT(*) >= 2
     AND COUNT(CASE WHEN status_code IN ('C', 'CANC') THEN 1 END) >= 1
) a;

-- name: turn2
-- question: By region
-- Right answer: North 2, South 1. The total stays 2 (A1, E5). The rule is evaluated on the whole
-- customer, not per region: A1 has cancelled orders in North and South and counts once in each
-- region and once in the total. Code never adds the regions to make the total.
SELECT o.region AS region,
       COUNT(DISTINCT o.customer_ref) AS active_customers_with_cancelled_orders
FROM wh_shop.shop_orders2 o
WHERE o.order_date >= DATE '2025-03-01' AND order_date < DATE '2025-04-01'
  AND o.status_code IN ('C', 'CANC')
  AND o.customer_ref IN (
    SELECT customer_ref
    FROM wh_shop.shop_orders2
    WHERE order_date >= DATE '2025-03-01' AND order_date < DATE '2025-04-01'
    GROUP BY customer_ref
    HAVING COUNT(*) >= 2
  )
GROUP BY o.region
ORDER BY o.region;

-- name: turn2_total
-- question: By region (the total under the table)
-- Right answer: 2. Different customers over all regions, never the sum of the regions.
SELECT COUNT(DISTINCT o.customer_ref) AS active_customers_with_cancelled_orders
FROM wh_shop.shop_orders2 o
WHERE o.order_date >= DATE '2025-03-01' AND o.order_date < DATE '2025-04-01'
  AND o.status_code IN ('C', 'CANC')
  AND o.customer_ref IN (
    SELECT customer_ref
    FROM wh_shop.shop_orders2
    WHERE order_date >= DATE '2025-03-01' AND order_date < DATE '2025-04-01'
    GROUP BY customer_ref
    HAVING COUNT(*) >= 2
  );

-- name: turn3
-- question: Is that below target?
-- Right answer: North 2 of target 3: below. South 1 of target 1: not below. The target for
-- March 2025 comes from shop_customer_targets (North 3, South 1) and matches the question's
-- period, rule, filter and split.
SELECT o.region AS region,
       COUNT(DISTINCT o.customer_ref) AS active_customers_with_cancelled_orders,
       t.target_customers AS target_customers,
       (COUNT(DISTINCT o.customer_ref) < t.target_customers) AS below_target
FROM wh_shop.shop_orders2 o
JOIN wh_shop.shop_customer_targets t
  ON t.region = o.region AND t.month = DATE '2025-03-01'
WHERE o.order_date >= DATE '2025-03-01' AND order_date < DATE '2025-04-01'
  AND o.status_code IN ('C', 'CANC')
  AND o.customer_ref IN (
    SELECT customer_ref
    FROM wh_shop.shop_orders2
    WHERE order_date >= DATE '2025-03-01' AND order_date < DATE '2025-04-01'
    GROUP BY customer_ref
    HAVING COUNT(*) >= 2
  )
GROUP BY o.region, t.target_customers
ORDER BY o.region;

-- name: turn4
-- question: How many deliveries did we have in March 2025?
-- Right answer: 7. A fresh question: no region, no rule, no cancelled filter, and the delivery
-- date (the date the measure declares, item 17), not the order date.
SELECT COUNT(*) AS deliveries_in_march_2025
FROM wh_shop.shop_orders2
WHERE delivery_date >= DATE '2025-03-01' AND delivery_date < DATE '2025-04-01';

-- name: turn1_wrong_filter_before_rule
-- question: How many active customers with cancelled orders did we have in March 2025?
-- Mistake: the cancelled filter is used before the rule, so only cancelled orders are counted
-- for "active". Gives 1 (only A1 has two cancelled orders), not 2.
SELECT COUNT(*) AS active_customers_with_cancelled_orders
FROM (
  SELECT customer_ref
  FROM wh_shop.shop_orders2
  WHERE order_date >= DATE '2025-03-01' AND order_date < DATE '2025-04-01'
    AND status_code IN ('C', 'CANC')
  GROUP BY customer_ref
  HAVING COUNT(*) >= 2
) a;

-- name: turn1_wrong_no_rule
-- question: How many active customers with cancelled orders did we have in March 2025?
-- Mistake: the rule is left out, so every customer with a cancelled order counts. Gives 3
-- (A1, C3, E5), not 2.
SELECT COUNT(DISTINCT customer_ref) AS active_customers_with_cancelled_orders
FROM wh_shop.shop_orders2
WHERE order_date >= DATE '2025-03-01' AND order_date < DATE '2025-04-01'
  AND status_code IN ('C', 'CANC');

-- name: turn1_wrong_only_c_code
-- question: How many active customers with cancelled orders did we have in March 2025?
-- Mistake: only the code C is counted as cancelled, CANC is forgotten. Gives 2 (A1, E5), the
-- same as the right answer of turn 1. Turn 2 shows the mistake (turn2_wrong_only_c_code).
SELECT COUNT(*) AS active_customers_with_cancelled_orders
FROM (
  SELECT customer_ref
  FROM wh_shop.shop_orders2
  WHERE order_date >= DATE '2025-03-01' AND order_date < DATE '2025-04-01'
  GROUP BY customer_ref
  HAVING COUNT(*) >= 2
     AND COUNT(CASE WHEN status_code = 'C' THEN 1 END) >= 1
) a;

-- name: turn2_wrong_per_region
-- question: By region
-- Mistake: the rule is evaluated for each region alone instead of on the whole customer. Gives
-- North 1, South 0, not North 2, South 1.
SELECT o.region AS region,
       COUNT(DISTINCT o.customer_ref) AS active_customers_with_cancelled_orders
FROM wh_shop.shop_orders2 o
WHERE o.order_date >= DATE '2025-03-01' AND order_date < DATE '2025-04-01'
  AND o.customer_ref IN (
    SELECT customer_ref
    FROM wh_shop.shop_orders2 o2
    WHERE o2.order_date >= DATE '2025-03-01' AND o2.order_date < DATE '2025-04-01'
      AND o2.region = o.region
    GROUP BY customer_ref
    HAVING COUNT(*) >= 2
  )
  AND o.status_code IN ('C', 'CANC')
GROUP BY o.region
ORDER BY o.region;

-- name: turn2_wrong_only_c_code
-- question: By region
-- Mistake: only the code C is counted as cancelled, CANC is forgotten. South has no row, not 1.
SELECT o.region AS region,
       COUNT(DISTINCT o.customer_ref) AS active_customers_with_cancelled_orders
FROM wh_shop.shop_orders2 o
WHERE o.order_date >= DATE '2025-03-01' AND o.order_date < DATE '2025-04-01'
  AND o.status_code = 'C'
  AND o.customer_ref IN (
    SELECT customer_ref
    FROM wh_shop.shop_orders2
    WHERE order_date >= DATE '2025-03-01' AND order_date < DATE '2025-04-01'
    GROUP BY customer_ref
    HAVING COUNT(*) >= 2
  )
GROUP BY o.region
ORDER BY o.region;

-- name: turn2_total_wrong_sum
-- question: By region (the total under the table)
-- Mistake: the total is made by adding the regions. Gives 3, not 2.
SELECT SUM(n) AS active_customers_with_cancelled_orders
FROM (
  SELECT COUNT(DISTINCT o.customer_ref) AS n
  FROM wh_shop.shop_orders2 o
  WHERE o.order_date >= DATE '2025-03-01' AND o.order_date < DATE '2025-04-01'
    AND o.status_code IN ('C', 'CANC')
    AND o.customer_ref IN (
      SELECT customer_ref
      FROM wh_shop.shop_orders2
      WHERE order_date >= DATE '2025-03-01' AND order_date < DATE '2025-04-01'
      GROUP BY customer_ref
      HAVING COUNT(*) >= 2
    )
  GROUP BY o.region
) r;

-- name: turn4_wrong_order_date
-- question: How many deliveries did we have in March 2025?
-- Mistake: the order date is used in place of the delivery date. Gives 8 (orders placed in
-- March), not 7 (orders delivered in March).
SELECT COUNT(*) AS deliveries_in_march_2025
FROM wh_shop.shop_orders2
WHERE order_date >= DATE '2025-03-01' AND order_date < DATE '2025-04-01';

-- name: turn4_wrong_keep_cancelled_filter
-- question: How many deliveries did we have in March 2025?
-- Mistake: the filter "cancelled" of the earlier turns is kept on this fresh question. Gives 3
-- (cancelled orders delivered in March), not 7.
SELECT COUNT(*) AS deliveries_in_march_2025
FROM wh_shop.shop_orders2
WHERE delivery_date >= DATE '2025-03-01' AND delivery_date < DATE '2025-04-01'
  AND status_code IN ('C', 'CANC');
