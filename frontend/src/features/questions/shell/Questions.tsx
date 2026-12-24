import { lazy, Suspense, useEffect, useState } from "react";
import { useQuery } from "@tanstack/react-query";
import { ArrowUpRight, Grid2X2, Layers, Plus, SquarePen } from "lucide-react";
import { api, ApiError, type Schemas } from "../../../api/client";
import { errorText } from "../../../api/errors";
import { useTheme } from "../../../styles/theme";
import { Alert } from "../../../components/Alert";
import { AskPage } from "../ask/AskPage";
import { useChats } from "../ask/chats";
import { Transcript } from "../ask/Transcript";
import { SaveButton } from "../history/SaveButton";
import { Dialog } from "./Dialog";
import { Seg } from "./controls";
import { preview } from "./features";
import { go, useRoute } from "./route";
import { TokenScreen } from "./TokenScreen";
import "./questions.css";

// The condition stands here, not only in features.ts, so that a normal build has no mocks in it.
const previews =
  import.meta.env.DEV || import.meta.env.MODE === "mocks"
    ? {
        Screen: lazy(() => import("../../../mocks/Previews").then((m) => ({ default: m.PreviewScreen }))),
        List: lazy(() => import("../../../mocks/Previews").then((m) => ({ default: m.PreviewList }))),
      }
    : null;

export function Questions() {
  const me = useQuery({
    queryKey: ["me"],
    queryFn: api.me,
    staleTime: Infinity,
    retry: (count, error) => count < 2 && error instanceof ApiError && error.code === "network",
  });
  return (
    <div className="qa-workspace min-h-screen bg-page">
      {me.data ? (
        <Workspace me={me.data} />
      ) : me.error ? (
        <main className="mx-auto max-w-[640px] px-4 py-12">
          <Alert
            tone="err"
            role="alert"
            title="Cephei cannot be opened"
            actions={
              <button type="button" className="btn" onClick={() => void me.refetch()}>
                Try again
              </button>
            }
          >
            <p>{errorText(me.error)}</p>
          </Alert>
        </main>
      ) : (
        <div role="status" className="p-8">
          Opening workspace…
        </div>
      )}
      <TokenScreen />
    </div>
  );
}

function Workspace({ me }: { me: Schemas["MeReply"] }) {
  const { page, id } = useRoute();
  const chat = useChats((s) => s.chats[id]);
  const [explore, setExplore] = useState(false);
  const { theme, setTheme } = useTheme();
  const inChat = page === "chat" && chat !== undefined;
  const inPreview = previews !== null && (page === "case" || page === "preview");
  useEffect(() => {
    if (page !== "chat") window.scrollTo(0, 0);
  }, [page, id]);
  return (
    <>
      <header className="noprint z-40 border-b border-border bg-surface lg:sticky lg:top-0">
        <div className="mx-auto flex max-w-[1500px] flex-wrap items-center gap-3 px-4 py-3 lg:px-8">
          <button type="button" className="row text-xl font-semibold tracking-tight" onClick={() => { go("ask"); }}>
            <Layers className="text-brand" size={24} aria-hidden="true" />
            Cephei
          </button>
          <nav aria-label="Pages" className="flex gap-1 md:ml-5">
            <button
              type="button"
              aria-current={inPreview ? undefined : "page"}
              className={"row rounded-lg px-3 py-2 text-[13px] font-medium hover:bg-subtle " + (inPreview ? "text-muted" : "bg-brand-soft text-brand")}
              onClick={() => { go("ask"); }}
            >
              <SquarePen size={15} aria-hidden="true" />
              Ask
            </button>
          </nav>
          {me.onboarding_url && /^https?:\/\//.test(me.onboarding_url) && (
            <a className="link ml-auto" href={me.onboarding_url}>
              Onboarding <ArrowUpRight size={14} aria-hidden="true" />
            </a>
          )}
        </div>
      </header>
      <main className="mx-auto max-w-[1460px] px-4 sm:px-7 lg:px-10">
        <div className="split noprint sticky top-0 z-30 mb-4 bg-page py-3 lg:top-[61px]">
          {/* The Ask page shows it under the box. */}
          {(inChat || inPreview) && <p className="sub">{me.data_as_of_text}</p>}
          <div className="wrap ml-auto">
            {preview && (
              <Seg label="Style" options={["Light", "Dark"]} value={theme === "dark" ? 1 : 0} set={(i) => { setTheme(i === 1 ? "dark" : "light"); }} />
            )}
            {inChat && (
              <>
                <SaveButton />
                <button type="button" className="btn" onClick={() => { go("ask"); }}>
                  <Plus size={15} aria-hidden="true" />
                  New chat
                </button>
              </>
            )}
            {previews && (
              <button type="button" className="btn" aria-label="Explore" onClick={() => { setExplore(true); }}>
                <Grid2X2 size={14} aria-hidden="true" />
                <span className="hidden sm:inline">Explore</span>
              </button>
            )}
          </div>
        </div>
        <div className="pb-6">
          {inPreview ? (
            <Suspense fallback={<p role="status">Opening…</p>}>
              <previews.Screen key={page + "/" + id} page={page} id={id} />
            </Suspense>
          ) : inChat ? (
            <Transcript key={id} id={id} turns={chat} />
          ) : (
            <AskPage me={me} />
          )}
        </div>
      </main>
      {explore && previews && (
        <Dialog wide title="Explore the workspace" close={() => { setExplore(false); }}>
          <Suspense fallback={<p role="status">Opening…</p>}>
            <previews.List
              open={(where, what) => {
                setExplore(false);
                go(where, what);
              }}
            />
          </Suspense>
        </Dialog>
      )}
    </>
  );
}
