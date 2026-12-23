-- Expected results of the made-up bank for the onboarding items (task T1).
-- Written by hand from the data in data.py, never from the engine. Existing expected.sql is unchanged.
-- Item 7 (levels): region, state, city; "Springfield" is one city name in two states (S1, S2) with
-- different overdue amounts, so one lower value has several upper values.
-- Item 10 (up is good or bad): overdue amount has desired_direction decrease (down is good).

-- name: overdue_by_region
-- question: What is the overdue amount per region?
SELECT region, SUM(overdue_amount)
FROM wh_bank.bank_locations
GROUP BY region
ORDER BY region;

-- name: one_level_down_in_seeland
-- question: In region Seeland, go one level down (from region to state): what is the overdue amount per state?
SELECT state, SUM(overdue_amount)
FROM wh_bank.bank_locations
WHERE region = 'Seeland'
GROUP BY state
ORDER BY state;

-- name: overdue_in_springfield
-- question: What is the overdue amount in Springfield (one row per state, two states)?
SELECT state, SUM(overdue_amount)
FROM wh_bank.bank_locations
WHERE city = 'Springfield'
GROUP BY state
ORDER BY state;
