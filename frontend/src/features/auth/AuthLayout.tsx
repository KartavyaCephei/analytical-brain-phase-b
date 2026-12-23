import type { ReactNode } from "react";
import { PanelArcs } from "../../components/Arcs";
import { Headline } from "../../components/Headline";
import { Wordmark } from "../../shell/Wordmark";

type AuthLayoutProps = {
  title: string;
  subtitle: string;
  children: ReactNode;
};

/**
 * The sign-in and invite pages: the opening of the product. A charcoal panel with
 * unfolding arcs and the promise; the form sits on the cream page beside it.
 */
export function AuthLayout({ title, subtitle, children }: AuthLayoutProps) {
  return (
    <div className="grid min-h-screen lg:grid-cols-[minmax(0,1.15fr)_minmax(0,1fr)]">
      <aside aria-hidden="true" className="relative hidden overflow-hidden bg-ink p-12 lg:flex lg:flex-col lg:justify-between">
        <PanelArcs />
        <div className="relative">
          <Wordmark />
        </div>
        <div className="relative max-w-[480px]">
          <p className="mb-5 animate-fade text-xs font-semibold tracking-[0.16em] text-ink-muted uppercase">
            Business intelligence, set up with you
          </p>
          <Headline as="h2" tone="ink" text="Your numbers, finally clear." className="text-[64px] leading-[0.98]" />
          <p className="mt-6 max-w-sm animate-rise text-base text-ink-muted delay-4">
            We read your database, learn how your business works, and ask you only what the data can&apos;t tell us.
          </p>
          <span className="mt-6 block h-0.5 w-40 origin-left animate-grow-x bg-linear-to-r from-terracotta to-transparent delay-5" />
        </div>
      </aside>

      <main className="relative flex min-h-screen flex-col px-6 py-10 sm:px-14">
        <div className="lg:invisible">
          <Wordmark tone="page" />
        </div>
        <div className="flex flex-1 items-center">
          <div className="w-full max-w-[420px] py-10">
            <Headline text={title} className="text-[44px] leading-[1.02]" />
            <p className="mt-3 animate-rise text-base text-text-2 delay-2">{subtitle}</p>
            <div className="mt-10 animate-rise delay-3">{children}</div>
          </div>
        </div>
        <p className="text-xs text-muted">We only ever read your data. We never change it.</p>
      </main>
    </div>
  );
}
