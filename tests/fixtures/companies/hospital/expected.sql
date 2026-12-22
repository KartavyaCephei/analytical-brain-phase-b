-- Expected results of the made-up hospital, written by hand. Open cases = the last counted day of EACH ward.

-- name: total
SELECT COUNT(*), SUM(wait_minutes) / NULLIF(COUNT(wait_minutes), 0) FROM wh_hosp.attendances;

-- name: wait_by_ward
SELECT w.ward_name, SUM(a.wait_minutes), COUNT(a.wait_minutes),
       SUM(a.wait_minutes) / NULLIF(COUNT(a.wait_minutes), 0)
FROM wh_hosp.attendances a
LEFT JOIN wh_hosp.wards w ON w.ward_ref = a.ward_ref
GROUP BY w.ward_name;

-- name: open_cases
SELECT SUM(c.open_cases)
FROM wh_hosp.open_case_census c
JOIN (SELECT ward_ref, MAX(census_date) AS last_date FROM wh_hosp.open_case_census GROUP BY ward_ref) l
  ON l.ward_ref = c.ward_ref AND l.last_date = c.census_date;

-- name: missing_census_days
SELECT w.ward_name, CAST(d.day AS date)
FROM wh_hosp.wards w
CROSS JOIN generate_series(DATE '2025-04-01', DATE '2025-04-10', INTERVAL '1 day') AS d(day)
LEFT JOIN wh_hosp.open_case_census c ON c.ward_ref = w.ward_ref AND c.census_date = CAST(d.day AS date)
WHERE c.ward_ref IS NULL
ORDER BY 1, 2;

-- name: names_with_digits
SELECT ward_name FROM wh_hosp.wards WHERE ward_name ~ '[0-9]' ORDER BY ward_ref;

-- name: blank_waits
SELECT COUNT(*) FROM wh_hosp.attendances WHERE wait_minutes IS NULL;
