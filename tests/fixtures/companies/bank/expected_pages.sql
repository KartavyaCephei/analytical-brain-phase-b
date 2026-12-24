-- Expected results for bank (task T3, second company pages).
-- Written by hand from the data in data.py, never from the engine.
-- "Today" is 2025-05-01.
-- Last 30 complete days: 2025-04-01 to 2025-04-30.
-- 30 days before them: 2025-03-02 to 2025-03-31.
-- Conditions are written as >= first day AND < day after the last day.

-- name: main_measure_last_30_days
-- question: What is the daily overdue total for the last 30 complete days?
SELECT SUM(overdue_amount) FROM wh_bank.bank_daily_overdue
WHERE overdue_date >= DATE '2025-04-01' AND overdue_date < DATE '2025-05-01';

-- name: main_measure_30_days_before
-- question: What is the daily overdue total for the 30 days before the last 30 days?
SELECT SUM(overdue_amount) FROM wh_bank.bank_daily_overdue
WHERE overdue_date >= DATE '2025-03-02' AND overdue_date < DATE '2025-04-01';

-- name: default_kpis_last_30_days
-- question: What is the daily overdue total (default KPI) for the last 30 complete days?
SELECT SUM(overdue_amount) FROM wh_bank.bank_daily_overdue
WHERE overdue_date >= DATE '2025-04-01' AND overdue_date < DATE '2025-05-01';

-- name: default_kpis_30_days_before
-- question: What is the daily overdue total (default KPI) for the 30 days before the last 30 days?
SELECT SUM(overdue_amount) FROM wh_bank.bank_daily_overdue
WHERE overdue_date >= DATE '2025-03-02' AND overdue_date < DATE '2025-04-01';

-- name: top_5_ranking_dimension
-- question: What are the top regions by daily overdue total, with each region's share of the total?
SELECT region, SUM(overdue_amount),
       ROUND(100.0 * SUM(overdue_amount) / SUM(SUM(overdue_amount)) OVER (), 2)
FROM wh_bank.bank_daily_overdue
WHERE overdue_date >= DATE '2025-04-01' AND overdue_date < DATE '2025-05-01'
GROUP BY region
ORDER BY SUM(overdue_amount) DESC
LIMIT 5;

-- name: rest_of_the_ranking
-- question: What is the total overdue amount for regions NOT in the top 5?
SELECT SUM(overdue_amount) FROM wh_bank.bank_daily_overdue
WHERE overdue_date >= DATE '2025-04-01' AND overdue_date < DATE '2025-05-01'
  AND region NOT IN (
    SELECT region FROM wh_bank.bank_daily_overdue
    WHERE overdue_date >= DATE '2025-04-01' AND overdue_date < DATE '2025-05-01'
    GROUP BY region
    ORDER BY SUM(overdue_amount) DESC
    LIMIT 5
  );

-- name: main_measure_per_day
-- question: What is the daily overdue total per day?
SELECT overdue_date, SUM(overdue_amount)
FROM wh_bank.bank_daily_overdue
WHERE overdue_date >= DATE '2025-04-01' AND overdue_date < DATE '2025-05-01'
GROUP BY overdue_date
ORDER BY overdue_date;

-- name: main_measure_per_split_value
-- question: What is the daily overdue total per state (split dimension)?
SELECT state, COUNT(*), SUM(overdue_amount)
FROM wh_bank.bank_daily_overdue
WHERE overdue_date >= DATE '2025-04-01' AND overdue_date < DATE '2025-05-01'
GROUP BY state
ORDER BY state;

-- name: main_measure_per_week
-- question: What is the daily overdue total per week?
SELECT DATE_TRUNC('week', overdue_date)::date AS week_start, COUNT(*), SUM(overdue_amount)
FROM wh_bank.bank_daily_overdue
WHERE overdue_date >= DATE '2025-04-01' AND overdue_date < DATE '2025-05-01'
GROUP BY DATE_TRUNC('week', overdue_date)
ORDER BY week_start;

-- name: main_measure_with_filter
-- question: What is the daily overdue total for Springfield (filter dimension city)?
SELECT SUM(overdue_amount)
FROM wh_bank.bank_daily_overdue
WHERE city = 'Springfield'
  AND overdue_date >= DATE '2025-04-01' AND overdue_date < DATE '2025-05-01';

-- name: avg_overdue_per_row_last_30_days
-- question: What is the average overdue amount per row (non-additive measure) for the last 30 days?
SELECT SUM(overdue_amount) / COUNT(*)
FROM wh_bank.bank_daily_overdue
WHERE overdue_date >= DATE '2025-04-01' AND overdue_date < DATE '2025-05-01';

-- name: avg_overdue_per_row_30_days_before
-- question: What is the average overdue amount per row (non-additive measure) for the 30 days before?
SELECT SUM(overdue_amount) / COUNT(*)
FROM wh_bank.bank_daily_overdue
WHERE overdue_date >= DATE '2025-03-02' AND overdue_date < DATE '2025-04-01';
