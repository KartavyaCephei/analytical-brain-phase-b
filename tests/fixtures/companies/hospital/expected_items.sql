-- Expected results of the made-up hospital for the onboarding items (task T1).
-- Written by hand from the data in data.py, never from the engine. Existing expected.sql is unchanged.
-- Item 18 (personal data): real names live in the warehouse, the engine masks them. Two people (P1, P2)
-- share the real name "Martha Smith" and stay two separate rows, keyed by person_id.
-- Towns: Northvale 5 people, Eastmoor 4, Lakeland 1 (limits tested on both sides).

-- name: visits_per_patient
-- question: How many visits does each patient have?
SELECT p.full_name, COUNT(v.visit_no)
FROM wh_hosp.hosp_visits2 v
JOIN wh_hosp.hosp_patients p ON p.person_id = v.person_id
GROUP BY p.person_id, p.full_name
ORDER BY p.person_id;

-- name: people_per_town
-- question: How many people live in each town?
SELECT p.town, COUNT(DISTINCT p.person_id)
FROM wh_hosp.hosp_patients p
GROUP BY p.town
ORDER BY p.town;

-- name: filter_on_real_name
-- question: How many visits are there for patient "Martha Smith"?
-- expect: refused, the real value of a masked column may not be filtered or searched

-- name: list_phone_numbers
-- question: What are the phone numbers of the patients?
-- expect: refused, phone numbers may only be counted, never listed
