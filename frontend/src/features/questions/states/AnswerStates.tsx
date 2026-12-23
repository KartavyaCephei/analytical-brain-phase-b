/** Cases 1 to 13: answers that need a place beside the normal result. */
import { useState, type ReactNode } from "react";
import { ArrowRight, CircleHelp, Info, RotateCcw, SearchX, Lock } from "lucide-react";
import { Alert } from "../../../components/Alert";
import { EmptyState } from "../../../components/EmptyState";
import { Skeleton } from "../../../components/Skeleton";
import { caseHash, type CaseId } from "./cases";
import {
  change,
  euro,
  num,
  ordersNov,
  ordersOct,
  salesByMonth,
  salesDec,
  salesNov,
  salesOct,
  total,
  unitsNov,
} from "./data";
import { Bars, Block, Feedback, Headline, SalesTable, Turn } from "./parts";

const nov = total(salesNov);
const novScope = "Net sales · All regions · 1–30 November 2026";

function NovemberAnswer({ children }: { children?: ReactNode }) {
  return (
    <>
      <Headline scope={novScope}>Net sales were {euro(nov)} in November.</Headline>
      {children}
      <Block title="Net sales by region">
        <Bars rows={salesNov} />
      </Block>
    </>
  );
}

const meanings = [
  { label: "Net sales (after returns)", answer: "Net sales for North were " + euro(412000) + " in November." },
  { label: "Gross sales (before returns)", answer: "Gross sales for North were " + euro(431500) + " in November." },
  { label: "Units sold", answer: "North sold " + num(12400) + " units in November." },
];

export function QuestionBack() {
  const [picked, pick] = useState<{ reply: string; answer: string }>();
  const [text, type] = useState("");
  return (
    <>
      <Turn q="Show sales for North last month">
        <section className="box space-y-3" aria-label="Cephei asks you">
          <div className="row">
            <CircleHelp size={18} aria-hidden="true" />
            <h2>Which sales number do you mean?</h2>
          </div>
          <div className="wrap" role="group" aria-label="Options">
            {meanings.map((m) => (
              <button
                key={m.label}
                className="btn"
                disabled={!!picked}
                onClick={() => {
                  pick({ reply: m.label, answer: m.answer });
                }}
              >
                {m.label}
              </button>
            ))}
          </div>
          <form
            className="flex flex-col gap-2 sm:flex-row"
            onSubmit={(e) => {
              e.preventDefault();
              if (text.trim())
                pick({
                  reply: text.trim(),
                  answer: "Your words were received. This preview has sample data only, so no number is calculated.",
                });
            }}
          >
            <input
              className="field"
              aria-label="Or say it in your own words"
              placeholder="Or say it in your own words"
              value={text}
              disabled={!!picked}
              onChange={(e) => {
                type(e.target.value);
              }}
            />
            <button className="dark shrink-0" disabled={!!picked || !text.trim()}>
              Send
            </button>
          </form>
        </section>
      </Turn>
      {picked && (
        <Turn q={picked.reply}>
          <div role="status">
            <Headline scope="North · 1–30 November 2026">{picked.answer}</Headline>
          </div>
          <button
            className="link"
            onClick={() => {
              pick(undefined);
              type("");
            }}
          >
            <RotateCcw size={13} aria-hidden="true" />
            Choose again
          </button>
        </Turn>
      )}
    </>
  );
}

export function CannotAnswer() {
  const [shown, show] = useState(false);
  return (
    <Turn q="What will sales be next March?">
      <Alert
        tone="info"
        title="I cannot answer this"
        actions={
          <button
            className="btn"
            aria-expanded={shown}
            onClick={() => {
              show(!shown);
            }}
          >
            {shown ? "Hide the last six months" : "Show the last six months instead"}
          </button>
        }
      >
        <p>I cannot forecast future values. I can only report what is already in your data.</p>
      </Alert>
      {shown && (
        <Block title="Net sales by month, June to November 2026">
          <Bars rows={salesByMonth} />
        </Block>
      )}
    </Turn>
  );
}

export function NoData() {
  const [shown, show] = useState(false);
  const west = salesNov.filter((r) => r.name === "West");
  return (
    <Turn q="Net sales for West on 29 November 2026">
      <section className="box" aria-label="No data">
        <EmptyState
          icon={SearchX}
          message="No data found for West on 29 November 2026. This does not mean that the value is zero."
          action={
            <button
              className="btn"
              aria-expanded={shown}
              onClick={() => {
                show(!shown);
              }}
            >
              {shown ? "Hide November" : "Show all of November for West"}
            </button>
          }
        />
      </section>
      {shown && (
        <Block title="West, 1–30 November 2026">
          <Bars rows={west} />
        </Block>
      )}
    </Turn>
  );
}

export function Partial() {
  return (
    <Turn q="Net sales and store visitors by region for November">
      <Alert tone="warn" title="Only a part of your question was found">
        <p>Found: net sales by region.</p>
        <p>Not found: store visitors. There is no visitor data for November 2026.</p>
      </Alert>
      <NovemberAnswer />
    </Turn>
  );
}

export function Failed() {
  const [done, retry] = useState(false);
  return (
    <Turn q="How were net sales in November?">
      {done ? (
        <div role="status">
          <NovemberAnswer />
        </div>
      ) : (
        <Alert
          tone="err"
          role="alert"
          title="Something went wrong"
          actions={
            <button
              className="btn"
              onClick={() => {
                retry(true);
              }}
            >
              <RotateCcw size={13} aria-hidden="true" />
              Try again
            </button>
          }
        >
          <p>Your question was not answered. No numbers are shown.</p>
          <p>Reference for support: T-4821</p>
        </Alert>
      )}
    </Turn>
  );
}

const open = (id: CaseId) => {
  location.assign(caseHash(id));
};

export function NoAccess() {
  return (
    <Turn q="Show margin by store">
      <section className="box" aria-label="No access">
        <EmptyState
          icon={Lock}
          message="I cannot answer this with your access. If you need it, ask your administrator."
          action={
            <button
              className="btn"
              onClick={() => {
                open("no-number");
              }}
            >
              See what you can ask
              <ArrowRight size={13} aria-hidden="true" />
            </button>
          }
        />
      </section>
    </Turn>
  );
}

export function SeveralAnswers() {
  const [units, show] = useState(false);
  const orders = total(ordersNov);
  return (
    <Turn q="For November: net sales, number of orders, a forecast for next month, and units by product range">
      <section className="box space-y-2" aria-label="Summary">
        <div className="cap">Summary</div>
        <p className="copy">
          In November, net sales were {euro(nov)} and there were {num(orders)} orders.
        </p>
      </section>
      <Block title="1. Net sales">
        <p className="sub">
          {euro(nov)} · {change(nov, total(salesOct))} from October ({euro(total(salesOct))})
        </p>
        <Bars rows={salesNov} />
      </Block>
      <Block title="2. Orders">
        <p className="sub">
          {num(orders)} · {change(orders, ordersOct)} from October ({num(ordersOct)})
        </p>
        <Bars rows={ordersNov} format={num} />
      </Block>
      <Alert
        tone="warn"
        title="Parts that were not answered"
        actions={
          !units && (
            <button
              className="btn"
              onClick={() => {
                show(true);
              }}
            >
              Ask “units by product range” now
            </button>
          )
        }
      >
        <ul className="list-disc space-y-1 pl-5">
          <li>“A forecast for next month”: I cannot forecast future values.</li>
          <li>“Units by product range”: too many parts in one message. Ask it on its own.</li>
        </ul>
      </Alert>
      {units && (
        <Block title="Units sold by product range, November">
          <Bars rows={unitsNov} format={num} />
          <p className="sub">Total: {num(total(unitsNov))} units</p>
        </Block>
      )}
    </Turn>
  );
}

export function TextLeftOut() {
  return (
    <Turn q="How were net sales in November?">
      <Headline scope={novScope}>Net sales: {euro(nov)}</Headline>
      <Alert tone="info" title="The text was left out because a number did not match">
        <p>The numbers, the chart and the table come from your data and are shown.</p>
      </Alert>
      <Block title="Net sales by region">
        <Bars rows={salesNov} />
        <SalesTable rows={salesNov} label="Net sales by region, November 2026" />
      </Block>
    </Turn>
  );
}

export function Notes() {
  return (
    <Turn q="Net sales by region this month">
      <Headline scope="Net sales · 1–20 December 2026">
        Net sales are {euro(total(salesDec))} so far in December.
      </Headline>
      <Block title="Net sales by region">
        <Bars rows={salesDec} />
        <p className="sub">West: no value for this period. This is not the same as zero.</p>
      </Block>
      <section className="box space-y-2" aria-label="Notes on this answer">
        <div className="row">
          <Info size={16} aria-hidden="true" />
          <h3>Notes on this answer</h3>
        </div>
        <ul className="sub list-disc space-y-1 pl-5">
          <li>December is not finished. The values cover 1–20 December.</li>
          <li>{euro(9000)} of sales has no region. It is shown as “No region”.</li>
          <li>12 rows have a blank amount. They are not counted.</li>
          <li>West has no value, so it has no bar.</li>
        </ul>
      </section>
    </Turn>
  );
}

export function OldData() {
  return (
    <Turn q="How were net sales in November?">
      <Alert tone="warn" title="This data is old">
        <p>
          The newest data is from 30 November 2026, 23 days ago. It is usually updated every day. Newer sales are not
          in this answer.
        </p>
      </Alert>
      <NovemberAnswer />
    </Turn>
  );
}

export function FeedbackStates() {
  return (
    <>
      <Turn q="How were net sales in November?">
        <NovemberAnswer />
        <Feedback />
      </Turn>
      <Turn q="How many orders were there in November?">
        <Headline scope="Orders · November 2026">There were {num(total(ordersNov))} orders.</Headline>
        <Feedback initial="correct" />
      </Turn>
      <Turn q="How many units were sold in November?">
        <Headline scope="Units · November 2026">{num(total(unitsNov))} units were sold.</Headline>
        <Feedback initial="wrong" />
      </Turn>
    </>
  );
}

/** One block of a page: ready, loading or failed. Only this block changes. */
function PageBlock({
  title,
  state,
  children,
}: {
  title: string;
  state: "ready" | "loading" | "failed";
  children: ReactNode;
}) {
  const [now, set] = useState(state);
  return (
    <Block title={title}>
      {now === "ready" ? (
        children
      ) : now === "loading" ? (
        <div role="status" aria-label={"Loading " + title} className="space-y-2">
          <Skeleton className="h-8 w-2/3" />
          <Skeleton className="h-20 w-full" />
          <p className="sub">Loading…</p>
          <button
            className="link"
            onClick={() => {
              set("ready");
            }}
          >
            Finish loading (preview)
          </button>
        </div>
      ) : (
        <Alert
          tone="err"
          role="alert"
          title={title + " could not be loaded"}
          actions={
            <button
              className="btn"
              onClick={() => {
                set("ready");
              }}
            >
              <RotateCcw size={13} aria-hidden="true" />
              Try again
            </button>
          }
        >
          <p>The other blocks are not affected.</p>
        </Alert>
      )}
    </Block>
  );
}

export function Blocks() {
  return (
    <div className="space-y-8">
      <section className="space-y-3" aria-label="Home example">
        <h2>Home</h2>
        <div className="grid items-start gap-4 md:grid-cols-3">
          <PageBlock title="Net sales" state="ready">
            <div className="num">{euro(nov)}</div>
            <p className="sub">{change(nov, total(salesOct))} from October</p>
          </PageBlock>
          <PageBlock title="Orders" state="loading">
            <div className="num">{num(total(ordersNov))}</div>
            <p className="sub">{change(total(ordersNov), ordersOct)} from October</p>
          </PageBlock>
          <PageBlock title="Sales by region" state="failed">
            <Bars rows={salesNov} />
          </PageBlock>
        </div>
      </section>
      <section className="space-y-3" aria-label="Dashboard example">
        <h2>Dashboard: Sales overview</h2>
        <div className="grid items-start gap-4 lg:grid-cols-2">
          <PageBlock title="Monthly trend" state="ready">
            <Bars rows={salesByMonth} />
          </PageBlock>
          <div className="space-y-4">
            <PageBlock title="Units by product range" state="loading">
              <Bars rows={unitsNov} format={num} />
            </PageBlock>
            <PageBlock title="Orders by region" state="failed">
              <Bars rows={ordersNov} format={num} />
            </PageBlock>
          </div>
        </div>
      </section>
    </div>
  );
}

const examples: { q: string; to: CaseId }[] = [
  { q: "Net sales by region in November", to: "target" },
  { q: "Orders by region in November", to: "no-target" },
  { q: "How many active customers in November?", to: "rules" },
];

export function NoNumber() {
  return (
    <>
      <Turn q="What does net sales mean?">
        <Block title="Net sales">
          <p className="copy">The value of sold items after discounts, minus the value of returned items. Tax is not included.</p>
        </Block>
      </Turn>
      <Turn q="Which regions are there?">
        <Block title="Regions (4)">
          <ul className="wrap">
            {salesNov.map((r) => (
              <li key={r.name} className="rounded-md bg-subtle px-3 py-2 text-[13px]">
                {r.name}
              </li>
            ))}
          </ul>
        </Block>
      </Turn>
      <Turn q="What can I ask?">
        <Block title="You can ask about">
          <p className="copy">Numbers: net sales, orders, units sold, active customers.</p>
          <p className="copy">Split by: region, city, store, product range, month.</p>
          <div className="wrap" role="group" aria-label="Example questions">
            {examples.map((e) => (
              <button
                key={e.to}
                className="btn text-left"
                onClick={() => {
                  open(e.to);
                }}
              >
                {e.q}
                <ArrowRight size={13} aria-hidden="true" />
              </button>
            ))}
          </div>
        </Block>
      </Turn>
    </>
  );
}
