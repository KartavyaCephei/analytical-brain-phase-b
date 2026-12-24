import { useState, type ReactNode } from "react";
import { Bars } from "../features/questions/charts/Bars";
import { Block } from "../features/questions/saved/Block";
import { orders, sales } from "./answers";
import { bars, change, euro, num, total } from "./make";

/** Case 12: one block of a page is loading or failed; the others are not affected. */
function Shown({ title, start, children }: { title: string; start: "ready" | "loading" | "failed"; children: ReactNode }) {
  const [state, set] = useState(start);
  return (
    <Block title={title} state={state} retry={() => { set("ready"); }}>
      {children}
    </Block>
  );
}
function Regions({ title, rows, format }: { title: string; rows: typeof sales; format?: (n: number) => string }) {
  const v = bars(title, rows, format);
  return v.data ? <Bars visual={v} data={v.data} /> : null;
}

export function BlocksCase() {
  return (
    <div className="mx-auto max-w-[1100px] space-y-8">
      <section className="space-y-3" aria-label="Home example">
        <h2>Home</h2>
        <div className="grid items-start gap-4 md:grid-cols-3">
          <Shown title="Net sales" start="ready">
            <div className="num">{euro(total(sales))}</div>
            <p className="sub">{change(total(sales), 1250000)} from October</p>
          </Shown>
          <Shown title="Orders" start="loading">
            <div className="num">{num(total(orders))}</div>
          </Shown>
          <Shown title="Sales by region" start="failed">
            <Regions title="Sales by region" rows={sales} />
          </Shown>
        </div>
      </section>
      <section className="space-y-3" aria-label="Dashboard example">
        <h2>Dashboard: Sales overview</h2>
        <div className="grid items-start gap-4 lg:grid-cols-2">
          <Shown title="Net sales by region" start="ready">
            <Regions title="Net sales by region" rows={sales} />
          </Shown>
          <Shown title="Orders by region" start="failed">
            <Regions title="Orders by region" rows={orders} format={num} />
          </Shown>
        </div>
      </section>
    </div>
  );
}
