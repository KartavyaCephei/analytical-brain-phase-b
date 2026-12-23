import { screen, waitFor, within } from "@testing-library/react";
import userEvent from "@testing-library/user-event";
import { http, HttpResponse } from "msw";
import { describe, expect, it } from "vitest";
import { mockStatus } from "../../../mocks/data";
import { resetMockState } from "../../../mocks/handlers";
import { server } from "../../../mocks/server";
import { renderApp } from "../../../test/render";

describe("Working screen", () => {
  it("lists the steps the status reports, in the user's words, with counts and findings", async () => {
    resetMockState({ stage: "understanding" });
    const status = mockStatus("understanding");
    status.working = true;
    status.steps = [
      { step: "measure_tables", state: "done", done: 74, total: 74, failed: 0 },
      { step: "personal_data", state: "running", done: 52, total: 74, failed: 0 },
      { step: "data_problems", state: "pending", done: null, total: null, failed: 0 },
    ];
    status.findings = { personal_data_columns: 12, data_problems: 31, misnamed_tables: 0 };
    server.use(http.get("*/api/onboarding/status", () => HttpResponse.json(status)));

    renderApp("/onboarding/working");

    const progress = await screen.findByRole("list", { name: "Progress" });
    const rows = within(progress).getAllByRole("listitem");
    expect(rows.map((r) => r.textContent)).toEqual([
      "Measuring your tables, done74 of 74 tables",
      "Looking for personal data, in progress52 of 74 tables",
      "Looking for data problems, not started",
    ]);
    expect(screen.getByRole("region", { name: "Analysis details" })).toBeVisible();
    const log = within(screen.getByRole("region", { name: "Analysis details" }));
    await userEvent.click(await log.findByText("sales.pri_sales19"));
    expect((await log.findAllByText("Method · sample")).length).toBeGreaterThan(0);
    expect(log.getAllByText(/% null/).length).toBeGreaterThan(0);
    expect(log.getAllByText(/% empty/).length).toBeGreaterThan(0);
    expect(log.getAllByText(/ distinct$/).length).toBeGreaterThan(0);
    const found = screen.getByRole("region", { name: "What we've found so far" });
    expect(within(found).getByText("columns with personal data (will be hidden)")).toBeInTheDocument();
    expect(within(found).getByText("31")).toBeInTheDocument();
    // Nothing found of a kind: not listed.
    expect(within(found).queryByText(/names don't match/)).not.toBeInTheDocument();
  });

  it("shows no progress list or findings when the status has none", async () => {
    resetMockState({ stage: "understanding" });
    const status = mockStatus("understanding");
    status.steps = [];
    server.use(http.get("*/api/onboarding/status", () => HttpResponse.json(status)));

    renderApp("/onboarding/working");

    expect(await screen.findByRole("heading", { name: "We're analysing your data" })).toBeInTheDocument();
    expect(screen.queryByRole("list", { name: "Progress" })).not.toBeInTheDocument();
    expect(screen.queryByRole("region", { name: "What we've found so far" })).not.toBeInTheDocument();
  });
});

it.each([
  ["review_2", "Check our understanding"],
  ["review_3", "Confirm your business logic"],
] as const)("opens %s from a stale Working URL", async (stage, name) => {
  resetMockState({ stage });
  renderApp("/onboarding/working");
  expect(await screen.findByRole("heading", { level: 1, name })).toBeInTheDocument();
});

describe("Working screen: a stopped run", () => {
  it("says the analysis stopped and lets an admin try again", async () => {
    resetMockState({ stage: "understanding" });
    let retried = 0;
    server.use(
      http.post("*/api/onboarding/runs/retry", () => {
        retried += 1;
        return HttpResponse.json({ ...mockStatus("understanding"), working: true });
      }),
    );
    const user = userEvent.setup();

    renderApp("/onboarding/working");

    const alert = await screen.findByRole("alert");
    expect(alert).toHaveTextContent("The analysis stopped before it finished.");
    await user.click(within(alert).getByRole("button", { name: "Try again" }));
    await waitFor(() => { expect(retried).toBe(1); });
    await waitFor(() => { expect(screen.queryByRole("alert")).not.toBeInTheDocument(); });
  });

  it("asks others to get their admin to try again", async () => {
    resetMockState({ stage: "understanding", role: "business_reviewer" });

    renderApp("/onboarding/working");

    const alert = await screen.findByRole("alert");
    expect(alert).toHaveTextContent("Ask your admin to try again.");
    expect(within(alert).queryByRole("button", { name: "Try again" })).not.toBeInTheDocument();
  });

  it("shows no stopped notice while the run is working", async () => {
    resetMockState({ stage: "understanding" });
    const status = mockStatus("understanding");
    status.working = true;
    server.use(http.get("*/api/onboarding/status", () => HttpResponse.json(status)));

    renderApp("/onboarding/working");

    expect(await screen.findByRole("heading", { name: "We're analysing your data" })).toBeInTheDocument();
    expect(screen.queryByRole("alert")).not.toBeInTheDocument();
  });
});

it.each(["scan_tables","measure_tables","personal_data","data_problems","describe","joins","levels","rules","metrics","drivers","check_numbers"] as const)("shows the active %s animation and reported counts", async (step) => {
  resetMockState({stage:"understanding"});
  const status = mockStatus("understanding");
  status.working = true;
  status.steps = [{ step, state:"running", done: 14, total: 32, failed: 0 }];
  server.use(http.get("*/api/onboarding/status",()=>HttpResponse.json(status)));
  renderApp("/onboarding/working");
  const scene = await screen.findByRole("region",{name:"Agent workspace"});
  expect(scene).toHaveAttribute("data-agent",step);
  expect(within(scene).queryByRole("progressbar")).not.toBeInTheDocument();
  expect(within(screen.getByRole("list",{name:"Progress"})).getByText("14 of 32 tables")).toBeVisible();
  expect(scene.querySelector("[data-loop]")).not.toBeNull();
});

it("opens selected tables and lets you inspect their fields", async () => {
  resetMockState({stage:"understanding"});
  const status = mockStatus("understanding");
  status.steps = [{step:"measure_tables",state:"running",done:2,total:74,failed:0}];
  server.use(http.get("*/api/onboarding/status",()=>HttpResponse.json(status)));
  renderApp("/onboarding/working");
  const user=userEvent.setup();
  const scene = await screen.findByRole("region",{name:"Agent workspace"});
  expect(within(scene).queryByRole("button",{name:/View .* tables/})).not.toBeInTheDocument();
  const details = within(await screen.findByRole("region",{name:"Analysis details"}));
  await user.type(await details.findByRole("searchbox",{name:"Filter analysis tables"}),"pri_sales19");
  await user.click(await details.findByText("sales.pri_sales19",{exact:true}));
  expect(await details.findByText("invoice_no",{exact:true})).toBeInTheDocument();
});

it("explains agent checks and opens the evidence behind each finding",async()=>{
  const {AnalysisDetails}=await import("./AnalysisDetails");
  const {render}=await import("@testing-library/react");
  const user=userEvent.setup();
  for(const [step,title,total,field] of [
    ["scan_tables","Discovery",3,"invoice_no"],["measure_tables","Profiling",3,"tax_amount"],
    ["personal_data","Sensitive columns",12,"mobile_no"],["data_problems","Data problems",23,"net_amount"],
    ["describe","Names to review",8,"pri_sales19"]
  ] as const){
    const view=render(<AnalysisDetails job={step} title={title} count={total} close={()=>{view.unmount();}}/>);
    const dialog=within(screen.getByRole("dialog"));
    expect(dialog.getAllByRole("article")).toHaveLength(total);
    expect(dialog.getAllByText(new RegExp(field)).length).toBeGreaterThan(0);
    await user.keyboard("{Escape}");
    expect(screen.queryByRole("dialog")).toBeNull();
  }
});

it("shows available review evidence outside demo playback",async()=>{
  resetMockState({stage:"understanding"});
  const status=mockStatus("understanding");
  status.steps=[{step:"personal_data",state:"running",done:5,total:7,failed:0}];
  status.findings.personal_data_columns=3;
  status.working=true;
  status.eta_seconds=125;
  server.use(http.get("*/api/onboarding/status",()=>HttpResponse.json(status)));
  renderApp("/onboarding/working");
  const user=userEvent.setup();
  await user.click(await screen.findByRole("button",{name:"Sensitive columns, 3 findings"}));
  expect(await screen.findByText("Mobile Number (3 tables)")).toBeInTheDocument();
  expect(screen.queryByText("retailers.mobile_no")).not.toBeInTheDocument();
  expect(screen.getByText(/3 min remaining/)).toBeInTheDocument();
});

it("keeps the header compact and shows motion in the agent workspace only", async () => {
  resetMockState({ stage: "understanding" });
  renderApp("/onboarding/working");
  const heading = await screen.findByRole("heading", {level: 1, name: "We're analysing your data"});
  expect(screen.queryByText(/Usually 10–20 min/i)).not.toBeInTheDocument();
  expect(heading.closest("main")?.querySelector('[data-motion="loom"]')).toBeNull();
  expect(await screen.findByRole("region", {name: "Agent workspace"})).toHaveAttribute("data-motion", "agents");
});

it("tells in plain words what is happening now, what is done and what comes next", async () => {
  resetMockState({ stage: "understanding" });
  const status = mockStatus("understanding");
  status.working = true;
  status.steps = [
    { step: "measure_tables", state: "done", done: 74, total: 74, failed: 0 },
    { step: "personal_data", state: "running", done: 52, total: 74, failed: 2 },
    { step: "data_problems", state: "pending", done: null, total: null, failed: 0 },
  ];
  server.use(http.get("*/api/onboarding/status", () => HttpResponse.json(status)));
  renderApp("/onboarding/working");

  const log = within(await screen.findByRole("region", { name: "Analysis details" }));
  const now = within(log.getByRole("article", { name: "Looking for personal information" }));
  expect(now.getByText("Happening now · step 2 of 3")).toBeInTheDocument();
  expect(now.getByText("52 of 74 tables done · 2 couldn't be checked")).toBeInTheDocument();
  expect(now.getByRole("progressbar")).toHaveAttribute("aria-valuenow", "52");
  expect(await now.findByText("Mobile Number (3 tables)")).toBeInTheDocument();

  const done = within(log.getByRole("article", { name: "We checked how complete your data is" }));
  expect(await done.findByText("sales.pri_sales19")).toBeInTheDocument();
  const next = within(log.getByRole("list", { name: "Coming next" }));
  expect(next.getAllByRole("listitem").map((li) => li.textContent)).toEqual([
    "Looking for things that need fixing",
    "Your review: check the names and findings",
    "How your tables connect, your rules and your numbers",
  ]);
  expect(log.queryByText(/^(Profiling|Privacy)$|batches of tables/)).not.toBeInTheDocument();
});

it("keeps looking for a finished agent's results while the run goes on", { timeout: 30000 }, async () => {
  resetMockState({ stage: "understanding" });
  let finish = false;
  let asked = 0;
  server.use(
    http.get("*/api/onboarding/status", () => {
      const status = mockStatus("understanding");
      status.working = true;
      status.steps = [
        { step: "data_problems", state: finish ? "done" : "running", done: 7, total: 7, failed: 0 },
        { step: "describe", state: "pending", done: null, total: null, failed: 0 },
      ];
      return HttpResponse.json(status);
    }),
    http.get("*/api/reviews/:n/cards", () => {
      // Saved only some time after the check is done.
      if (finish) asked += 1;
      const items = asked > 2
        ? [{ id: "late", section: "issues", technical_name: "staff.manager_id", title: "Missing managers", proposal: "", evidence: { why: [], numbers: [] } }]
        : [];
      return HttpResponse.json({ items, total: items.length, offset: 0, limit: 100 });
    }),
  );
  renderApp("/onboarding/working");

  const log = within(await screen.findByRole("region", { name: "Analysis details" }));
  const quality = within(log.getByRole("article", { name: "Looking for things that need fixing" }));
  expect(await quality.findByText(/Nothing found yet. It appears here/)).toBeInTheDocument();
  finish = true;
  expect(await log.findByText("Missing managers", {}, { timeout: 22000 })).toBeInTheDocument();
});

it("shows what is being checked and what was found without any clicks", async () => {
  resetMockState({ stage: "understanding" });
  const status = mockStatus("understanding");
  status.working = true;
  status.steps = [
    { step: "personal_data", state: "done", done: 7, total: 7, failed: 0 },
    { step: "joins", state: "done", done: null, total: null, failed: 0 },
    { step: "data_problems", state: "running", done: 3, total: 7, failed: 0 },
  ];
  server.use(
    http.get("*/api/onboarding/status", () => HttpResponse.json(status)),
    http.get("*/api/model/joins", () =>
      HttpResponse.json({
        items: ["a", "b", "c", "d", "e"].map((id) => ({
          id, from_name: "Orders " + id, to_name: "Dealers", from_columns: ["dealer_id"], to_columns: ["dealer_id"],
          join_type: "left", cardinality: "many_to_one", match_pct: 100, fan_out_risk: false, description: "",
        })),
        total: 5, offset: 0, limit: 100,
      }),
    ),
  );
  renderApp("/onboarding/working");

  const log = within(await screen.findByRole("region", { name: "Analysis details" }));
  expect(await log.findByText("Mobile Number (3 tables)")).toBeVisible();
  expect(await log.findByText("Orders a → Dealers")).toBeVisible();
  expect(log.getAllByText("100% match")).toHaveLength(3);
  const joined = within(log.getByRole("article", { name: "We worked out how your tables connect" }));
  expect(joined.getByText("+ 2 more")).toBeVisible();
  const now = within(log.getByRole("article", { name: "Looking for things that need fixing" }));
  expect(now.getByText("Your tables being checked")).toBeVisible();
  expect(await now.findByText("Pri Sales19")).toBeVisible();
});

it("opens completed analysis from the seven-step menu and continues to review",async()=>{
 resetMockState({stage:"review_2"});
 const {user}=renderApp("/onboarding/check-understanding");
 await user.click(await screen.findByRole("button",{name:/Onboarding progress, Step 4 of 7/}));
 await user.click(screen.getByRole("link",{name:"Data analysis"}));
 expect(await screen.findByRole("heading",{name:"Analysis complete"})).toBeVisible();
 await user.click(screen.getByRole("link",{name:"Continue to review"}));
 expect(await screen.findByRole("heading",{name:"Check our understanding"})).toBeVisible();
});
