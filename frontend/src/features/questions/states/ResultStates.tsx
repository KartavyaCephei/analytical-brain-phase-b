/** Cases 14 to 21: results that the onboarding items add to an answer. */
import { useState } from "react";
import { ArrowDown, ArrowUp, CalendarDays, CircleCheck, CircleAlert } from "lucide-react";
import { Alert } from "../../../components/Alert";
import {
  euro,
  levels,
  masked,
  num,
  ordersNov,
  returnLimit,
  returnRate,
  returners,
  salesNov,
  smallGroup,
  stores,
  targets,
  total,
  change,
  type Row,
} from "./data";
import { Bars, Block, Headline, SalesTable, Table, Turn } from "./parts";

const nov = total(salesNov);

export function DataProblem() {
  return (
    <>
      <Turn q="Net sales by region for November">
        <Headline scope="Net sales · November 2026">Net sales were {euro(nov)}.</Headline>
        <Alert tone="warn" title="Data problem (serious): the total may be too low">
          <p>Sales of East are missing for 3–5 November 2026. This is not repaired yet.</p>
        </Alert>
        <Block title="Net sales by region">
          <SalesTable rows={salesNov} label="Net sales by region, November 2026" />
        </Block>
      </Turn>
      <Turn q="How many orders were there in November?">
        <Headline scope="Orders · November 2026">There were {num(total(ordersNov))} orders.</Headline>
        <Alert tone="warn" title="Data problem">
          <p>Part of the data behind this answer has a known problem.</p>
        </Alert>
      </Turn>
    </>
  );
}

/** Better or worse is said with an icon and words, not only with colour. */
function Judgement({ better }: { better: boolean }) {
  const Icon = better ? CircleCheck : CircleAlert;
  return (
    <span className={"inline-flex items-center gap-1 font-semibold whitespace-normal " + (better ? "text-ok" : "text-err")}>
      <Icon size={14} aria-hidden="true" />
      {better ? "Better than target" : "Worse than target"}
    </span>
  );
}

export function Target() {
  const goal = total(targets);
  return (
    <>
      <Turn q="Are net sales on target in November?">
        <Headline scope="Net sales · November 2026">Net sales were {euro(nov)}.</Headline>
        <Block title="Against the benchmark “Monthly sales target 2026”">
          <Judgement better={nov >= goal} />
          <p className="copy">
            Target {euro(goal)}. Difference +{euro(nov - goal)} ({change(nov, goal)}). For net sales, higher is
            better.
          </p>
          <Table
            label="Net sales against Monthly sales target 2026"
            head={["Region", "Net sales", "Target", "Result"]}
            rows={salesNov.map((r, i) => {
              const t = targets[i]?.value ?? 0;
              return {
                key: r.name,
                cells: [r.name, euro(r.value), euro(t), <Judgement key="j" better={r.value >= t} />],
              };
            })}
          />
        </Block>
      </Turn>
      <Turn q="What was the return rate in November?">
        <Headline scope="Return rate · November 2026">The return rate was {returnRate.toFixed(1)}%.</Headline>
        <Block title="Against the benchmark “Return rate limit 2026”">
          <Judgement better={returnRate <= returnLimit} />
          <p className="copy">
            Target {returnLimit.toFixed(1)}% or lower. The rate is {(returnRate - returnLimit).toFixed(1)} points
            above it. For the return rate, lower is better.
          </p>
        </Block>
      </Turn>
    </>
  );
}

export function NoTarget() {
  return (
    <Turn q="Orders by region in November. Are they on target?">
      <Headline scope="Orders · November 2026">There were {num(total(ordersNov))} orders.</Headline>
      <Alert tone="info" title="No matching target exists">
        <p>There is no approved target for orders for this period and these regions. No better or worse is shown.</p>
      </Alert>
      <Block title="Orders by region">
        <Bars rows={ordersNov} format={num} />
      </Block>
    </Turn>
  );
}

export function Rules() {
  return (
    <Turn q="How many active customers did we have in November?">
      <Headline scope="Active customers · November 2026">There were {num(2340)} active customers.</Headline>
      <details className="box" open>
        <summary className="font-semibold">How this was calculated</summary>
        <div className="mt-3 space-y-3">
          <h3>Business rules</h3>
          <ul className="copy list-disc space-y-1 pl-5">
            <li>A customer is active with at least 1 order in the month.</li>
            <li>Cancelled orders are not counted.</li>
            <li>Test accounts are left out.</li>
          </ul>
          <h3>Filters</h3>
          <p className="copy">Order date 1–30 November 2026. All regions.</p>
        </div>
      </details>
    </Turn>
  );
}

export function Masked() {
  return (
    <Turn q="Top 5 customers by net sales in November">
      <Headline scope="Net sales · November 2026">Top 5 customers</Headline>
      <Alert tone="info" title="Names are masked">
        <p>Each row is one person. Two rows with the same masked name are two different people.</p>
      </Alert>
      <Block title="Customers">
        <Table
          label="Top 5 customers, names masked"
          head={["Row", "Customer", "Orders", "Net sales"]}
          textColumns={[1]}
          rows={masked.map((m, i) => ({
            key: String(i + 1),
            cells: [i + 1, m.name, num(m.orders), euro(m.value)],
          }))}
        />
      </Block>
    </Turn>
  );
}

export function SmallGroups() {
  const fewer = "Fewer than " + String(smallGroup);
  const shown = returners.filter((r): r is Row => r.value !== null);
  return (
    <Turn q="How many customers returned an item in November, by region?">
      <Headline scope="Customers with a return · November 2026">Customers with a return, by region</Headline>
      <Alert tone="info" title="Small groups are protected">
        <p>
          A group with fewer than {smallGroup} people is shown as “{fewer}”. No total is shown, so that the hidden
          value stays hidden.
        </p>
      </Alert>
      <Block title="Customers with a return">
        <Table
          label="Customers with a return by region"
          head={["Region", "Customers"]}
          rows={returners.map((r) => ({
            key: r.name,
            cells: [r.name, r.value === null ? fewer : num(r.value)],
          }))}
        />
        <h3>Groups that can be shown</h3>
        <Bars rows={shown} format={num} />
      </Block>
    </Turn>
  );
}

const plural = { region: "regions", city: "cities", store: "stores" };

export function LevelDown() {
  const [depth, setDepth] = useState(0);
  const [path, setPath] = useState<string[]>([]);
  const level = levels[depth] ?? "region";
  const next = levels[depth + 1];
  const inside = stores.filter((s) => path.every((name, i) => s[levels[i] ?? "region"] === name));
  const names = [...new Set(inside.map((s) => s[level]))];
  const rows = names.map((name) => ({
    name,
    value: total(inside.filter((s) => s[level] === name).map((s) => ({ name, value: s.value }))),
  }));
  const sum = total(rows);
  const where = path.at(-1) ?? "All regions";
  return (
    <Turn q="Net sales by region for November">
      <Headline scope={"Net sales · " + where + " · November 2026"}>Net sales were {euro(sum)}.</Headline>
      <Block title={"Net sales by " + level}>
        <div className="wrap">
          <button
            className="dark"
            disabled={!next}
            onClick={() => {
              setDepth(depth + 1);
            }}
          >
            <ArrowDown size={14} aria-hidden="true" />
            One level down
          </button>
          <button
            className="btn"
            disabled={depth === 0}
            onClick={() => {
              setDepth(depth - 1);
              setPath(path.slice(0, depth - 1));
            }}
          >
            <ArrowUp size={14} aria-hidden="true" />
            One level up
          </button>
          <span className="sub" role="status">
            {next ? "Showing " + plural[level] + "." : "Showing stores. There is no lower level."}
          </span>
        </div>
        <Bars rows={rows} />
        {next && path.length === depth && (
          <div className="wrap" role="group" aria-label={"Look inside one " + level}>
            <span className="sub">Look inside:</span>
            {names.map((name) => (
              <button
                key={name}
                className="btn"
                onClick={() => {
                  setPath([...path, name]);
                  setDepth(depth + 1);
                }}
              >
                {name}
              </button>
            ))}
          </div>
        )}
      </Block>
    </Turn>
  );
}

export function Notice() {
  return (
    <Turn q="How were net sales in November?">
      <Headline scope="Net sales · November 2026">Net sales were {euro(nov)}.</Headline>
      <section className="rounded-card border border-info-border bg-info-bg p-4" aria-label="Notice">
        <div className="row">
          <CalendarDays size={18} aria-hidden="true" className="text-info" />
          <h3>Notice · 10–12 November 2026</h3>
        </div>
        <p className="copy">New delivery partner started. This approved event falls inside the period of this answer.</p>
        <p className="sub">It is shown for information. It does not say that the event changed the numbers.</p>
      </section>
      <Block title="Net sales by region">
        <Bars rows={salesNov} />
      </Block>
    </Turn>
  );
}
