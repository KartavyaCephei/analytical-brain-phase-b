-- Expected results of the made-up subscription business for the onboarding items (task T1).
-- Written by hand from the data in data.py, never from the engine. Existing expected.sql is unchanged.
-- Item 5 (data problems) and item 15 (events) are recorded in beside_items.yaml, not as warehouse tables.
-- Item 14 (typical monthly change) usual_change: 0.05 on agreements.fee_total, source "historical team".

-- name: january_2024_fees
-- question: What were the monthly fees in January 2024?
SELECT SUM(monthly_fee) FROM wh_sub.agreements
WHERE began_on >= DATE '2024-01-01' AND began_on < DATE '2024-02-01';

-- name: march_2024_fees
-- question: What were the monthly fees in March 2024?
-- expect: notice, March fees may be misstated
SELECT SUM(monthly_fee) FROM wh_sub.agreements
WHERE began_on >= DATE '2024-03-01' AND began_on < DATE '2024-04-01';

-- name: june_2024_partial_fees
-- question: What were the monthly fees from 10 to 20 June 2024?
-- expect: notice, Some fees are blank in mid-June
SELECT SUM(monthly_fee) FROM wh_sub.agreements
WHERE began_on >= DATE '2024-06-10' AND began_on < DATE '2024-06-21';

-- name: july_2024_fees
-- question: What were the monthly fees in July 2024?
SELECT SUM(monthly_fee) FROM wh_sub.agreements
WHERE began_on >= DATE '2024-07-01' AND began_on < DATE '2024-08-01';

-- name: lakeland_event_fees
-- question: What were the monthly fees of members in Lakeland during the Spring sale?
-- expect: notice, Spring sale in Lakeland
SELECT SUM(a.monthly_fee) FROM wh_sub.agreements a
JOIN wh_sub.members m ON m.member_no = a.member_no
WHERE m.home_state = 'Lakeland'
  AND a.began_on >= DATE '2024-04-01' AND a.began_on < DATE '2024-06-01';

-- name: eastmoor_event_fees
-- question: What were the monthly fees of members in Eastmoor during the Spring sale?
SELECT SUM(a.monthly_fee) FROM wh_sub.agreements a
JOIN wh_sub.members m ON m.member_no = a.member_no
WHERE m.home_state = 'Eastmoor'
  AND a.began_on >= DATE '2024-04-01' AND a.began_on < DATE '2024-06-01';

-- name: typical_change_february
-- question: What is the typical monthly change of the fees?
SELECT SUM(monthly_fee) FROM wh_sub.agreements
WHERE began_on >= DATE '2024-02-01' AND began_on < DATE '2024-03-01';

-- name: typical_change_march
-- question: How do the fees change from February to March 2024?
SELECT SUM(monthly_fee) FROM wh_sub.agreements
WHERE began_on >= DATE '2024-03-01' AND began_on < DATE '2024-04-01';
