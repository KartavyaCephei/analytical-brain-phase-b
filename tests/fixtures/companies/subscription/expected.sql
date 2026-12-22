-- Expected results of the made-up subscription business, written by hand.

-- name: total
SELECT SUM(monthly_fee), COUNT(*), COUNT(DISTINCT member_no) FROM wh_sub.agreements;

-- name: agreements_and_members_by_plan
SELECT plan_name, COUNT(*), COUNT(DISTINCT member_no) FROM wh_sub.agreements GROUP BY plan_name;

-- name: fees_by_home_state
SELECT m.home_state, SUM(a.monthly_fee)
FROM wh_sub.agreements a
LEFT JOIN wh_sub.members m ON m.member_no = a.member_no
GROUP BY m.home_state;

-- name: open_end_dates
SELECT COUNT(*) FROM wh_sub.agreements WHERE ended_on IS NULL;

-- name: repeat_members
SELECT member_no, COUNT(*) FROM wh_sub.agreements GROUP BY member_no HAVING COUNT(*) > 1 ORDER BY member_no;

-- name: blank_states
SELECT COUNT(*) FROM wh_sub.members WHERE home_state IS NULL;
