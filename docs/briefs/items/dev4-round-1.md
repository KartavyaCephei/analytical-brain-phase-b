# Dev 4, round 1: confirmed numbers (task 2) and missing screens (task U1)

Read `docs/briefs/items/README.md` first. For the setup of your laptop: `docs/HANDOFF.md`, `README.md`. Make your own `.env`; nobody sends you one. You have no client data and need none.

## Task 2: confirmed numbers
**Goal.** A client confirmed "sales of October were X". A new version of the model that calculates another number must not go live.

**Today**
- `phase_b/offline/replay.py` compares two versions, but needs a plan runner. The only one that ships refuses to run (`offline/refusing_runner.py`).
- `phase_b/flow/b1_load.py`, function `load`: the lowest version of a client is served without any gate.

**Build, in this order**
1. **The plan runner.** It runs a stored plan of one model version at a fixed date through the real engine and the gateway, read-only, and returns the values. No AI. It does not need task 1, so start here.
2. **The check.** Runs the confirmed numbers of a client on a new version, with a check user who sees all rows. Result for each: number, expected, found, inside the allowed difference or not. The record is `ConfirmedNumber` (spec PLC-15); the lead delivers it in `phase_b/contracts/beside.py`.
3. **The gate.** One wrong number stops the new version. This is also true for the first version of a new client. A person can accept it with a name and a reason, as today.
4. **The engine check.** Fixed made-up cases run again when the engine changes, also when no model is published.

**Rules**
- A version that is live before this change stays live. No client stops.
- The period of a confirmed number is finished at its data cutoff. The report shows the cutoff.
- A version that is refused leaves the live version serving.
- A client without confirmed numbers works as today, and the report says that nothing was checked.
- The confirmed values are facts of the client. They are never in git, in logs or in the model that the AI sees.

**Finished when:** a wrong number stops a second version and a first version; a right one passes; an old live version keeps serving; an accepted one is logged with name and reason; the engine check finds a mistake that a test puts in on purpose.

**Your files:** `phase_b/offline/`, `phase_b/cli.py`, `phase_b/flow/b1_load.py`, new tests.

## Task U1: screens that the design does not have yet
Design only, in the branch `ui`. No connection to the server. Sample data is fine.
- The cases of section 4 in `docs/plans/2026-12-23-ui-live-plan.md`: question back to the user, "cannot answer" with the reason, no data, only a part, error, no access, several answers, text left out, notes, old data, correct / wrong buttons, loading and failure of one block, answers without a number.
- The new results: data problem under the answer; better or worse than target, with the name of the benchmark; "no matching target"; business rules in words; masked values with a row number; "fewer than N"; the button "one level down"; a dated notice.

**Finished when:** each case has a screen in the preview list, also on a phone and in the dark style.

## After this round
Round 2: task 6 (data problems and late data). Round 3: task 9 (benchmarks, typical change, notices). Then the UI: task 11 (Ask and Answer) and task 17 (Home).
