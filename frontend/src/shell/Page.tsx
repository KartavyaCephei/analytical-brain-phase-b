import type { ReactNode } from "react";
import { Loom, Observatory, type Reading } from "../components/DataMotion";

type PageProps = {
  headerAction?: ReactNode;
  signal?: string | number;
  reading?: Reading;
  split?: boolean;
  scene: "company" | "working" | "choose-data" | "ready" | "connect" | "check-understanding" | "confirm-logic" | "check-numbers";
  title: string;
  subtitle: string;
  /** "form" pages are 640px wide; review and table pages use up to 1200px. */
  width?: "form" | "wide";
  children: ReactNode;
  /** The sticky footer bar: Back on the left, the one primary action on the right. */
  footer?: ReactNode;
  side?: ReactNode;
};


export function Page({
  title, subtitle, headerAction, width = "form", children, footer, side, reading, signal = 0, split, scene,
}: PageProps) {
  const choosing = scene === "choose-data";
  const workspace = scene === "check-understanding" || scene === "confirm-logic";
  const heading = (
    <header className="text-left">
      <h1 className="animate-rise text-[32px] leading-[1.06] font-medium tracking-[-.05em] text-balance wrap-anywhere md:text-[40px]">{title}</h1>
      <p className="mt-3 max-w-2xl text-sm text-pretty text-muted md:text-base">{subtitle}</p>
    </header>
  );
  const actions = footer === undefined ? null : (
    <div className={`border-t border-border bg-surface ${split && !side ? "" : "sticky bottom-0 z-10"}`}>
      <div className="mx-auto flex w-full max-w-[1240px] flex-wrap items-center justify-between gap-2 px-4 py-3 md:flex-nowrap md:[&_button]:px-3 xl:px-8">
        {footer}
      </div>
    </div>
  );
  if (workspace) {
    return (
      <div className="flex min-w-0 flex-1 flex-col bg-surface">
        <div className="border-b border-border">
          <div className="mx-auto flex max-w-[1440px] flex-wrap items-center justify-between gap-3 px-5 py-4 md:px-8 [&_h1]:text-[28px] md:[&_h1]:text-[32px] [&_p]:mt-1 [&_p]:text-sm">
            {heading}
            {headerAction}
          </div>
        </div>
        <div className="mx-auto flex w-full max-w-[1440px] flex-1 flex-col gap-3 [&>[role=alert]]:mx-5 [&>[role=alert]]:mt-3">{children}</div>
        {actions}
      </div>
    );
  }
  if (reading && split) {
    return (
      <div className="grid flex-1 bg-surface lg:grid-cols-[minmax(0,43fr)_minmax(0,57fr)]">
        <div className="flex flex-wrap items-center justify-center gap-4 border-border bg-page p-4 max-lg:border-b lg:border-r lg:sticky lg:top-14 lg:h-[calc(100dvh-3.5rem)] lg:flex-col lg:flex-nowrap lg:justify-start lg:overflow-auto lg:px-8 lg:py-6">
          <div className="max-lg:order-1 max-lg:min-w-0 max-lg:flex-1 max-lg:[&_h1]:text-2xl lg:mt-auto lg:[&_header]:text-center">{heading}</div>
          <div className={side ? "w-32 shrink-0 md:w-48 lg:w-56 xl:w-64" : "w-32 shrink-0 md:w-48 lg:w-full lg:max-w-[370px]"}>
            <Observatory scene={scene} {...reading} />
          </div>
          <div className="mb-auto max-lg:order-2 max-lg:basis-full lg:max-w-md">{side}</div>
        </div>
        <div className="flex min-w-0 flex-col">
          <div className="mx-auto flex w-full max-w-[790px] flex-1 flex-col gap-5 px-4 py-7 md:px-7 xl:px-10">{children}</div>
          {actions}
        </div>
      </div>
    );
  }
  return (
    <div className="flex min-w-0 flex-1 flex-col">
      <div className={`mx-auto flex w-full max-w-[1240px] items-center px-5 max-sm:flex-col max-sm:items-start md:px-10 ${choosing ? "gap-3 pt-4 pb-4 md:gap-8" : "gap-5 py-5 md:gap-10 md:py-7"}`}>
        {reading ? (
          <div className="w-36 shrink-0 md:w-52"><Observatory scene={scene} {...reading} /></div>
        ) : (
          <Loom scene={scene} signal={signal} className={choosing ? "h-16 w-full shrink-0 sm:h-24 sm:w-[32%]" : "h-24 w-full shrink-0 sm:w-[45%] md:h-36 xl:h-44"} />
        )}
        {heading}
      </div>
      <div className={`mx-auto flex w-full flex-1 flex-col px-5 pb-10 md:px-10 ${choosing ? "gap-3" : "gap-6 pt-4"} ${width === "form" ? "max-w-[720px]" : "max-w-[1240px]"}`}>
        {children}
        {side}
      </div>
      {actions}
    </div>
  );
}
