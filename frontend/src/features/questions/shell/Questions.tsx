import { lazy, Suspense, useEffect, useState } from "react";
import { useQuery } from "@tanstack/react-query";
import { ArrowUpRight, Bell, FileText, Grid2X2, House, Layers, LayoutDashboard, PanelLeft, Plus, SquarePen, type LucideIcon } from "lucide-react";
import { api, ApiError, type Schemas } from "../../../api/client";
import { errorText } from "../../../api/errors";
import { useTheme } from "../../../styles/theme";
import { Alert } from "../../../components/Alert";
import { AskPage } from "../ask/AskPage";
import { useChats } from "../ask/chats";
import { Transcript } from "../ask/Transcript";
import { Evidence } from "../evidence/Evidence";
import { useConversations, useListsFollowAnswers } from "../history/data";
import { HistoryPage } from "../history/HistoryPage";
import { HistoryRail } from "../history/HistoryRail";
import { SaveButton } from "../history/SaveButton";
import { StoredChat } from "../history/StoredChat";
import { BoardScreen } from "../boards/BoardScreen";
import { BoardsPage } from "../boards/BoardsPage";
import { StartPage } from "../boards/StartPage";
import { HomeScreen } from "../home/HomeScreen";
import { WatchPage } from "../watch/WatchPage";
import { Dialog } from "./Dialog";
import { Seg } from "./controls";
import { features, preview } from "./features";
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

function PageLink({ name, icon: Icon, here, to }: { name: string; icon: LucideIcon; here: boolean; to: string }) {
  return (
    <button
      type="button"
      title={name}
      aria-current={here ? "page" : undefined}
      className={"row rounded-lg px-3 py-2 max-sm:px-2 text-[13px] font-medium hover:bg-subtle " + (here ? "bg-brand-soft text-brand" : "text-muted")}
      onClick={() => { go(to); }}
    >
      <Icon size={15} aria-hidden="true" />
      {/* On a phone only the page that is open has its name; the others are icons. */}
      <span className={here ? "" : "max-sm:sr-only"}>{name}</span>
    </button>
  );
}

function Workspace({ me }: { me: Schemas["MeReply"] }) {
  const { page, id } = useRoute();
  const chat = useChats((s) => s.chats[id]);
  const [open, setOpen] = useState<"explore" | "drawer" | "evidence" | null>(null);
  const close = () => { setOpen(null); };
  const { theme, setTheme } = useTheme();
  const inChat = page === "chat" && chat !== undefined;
  const inHistory = features.history && page === "history";
  const inHome = features.home && page === "home";
  const inWatch = features.watch && page === "watch";
  const inBoards = features.boards && (page === "boards" || (page === "board" && id !== ""));
  const old = features.history && page === "chat" && chat === undefined && id !== "";
  const rail = useConversations({ q: "", saved: false });
  useListsFollowAnswers();
  const proofs = (inChat ? chat : []).flatMap((t) => {
    const turnId = t.response?.turn_id ?? t.turnId;
    return turnId ? [{ turnId, question: t.question }] : [];
  });
  const inPreview = previews !== null && (page === "case" || page === "preview");
  useEffect(() => {
    if (page !== "chat") window.scrollTo(0, 0);
  }, [page, id]);
  useEffect(() => {
    if (!features.history) return;
    const press = (e: KeyboardEvent) => {
      if (!(e.ctrlKey || e.metaKey) || e.key.toLowerCase() !== "k") return;
      e.preventDefault();
      setOpen("drawer");
    };
    window.addEventListener("keydown", press);
    return () => {
      window.removeEventListener("keydown", press);
    };
  }, []);
  return (
    <>
      <header className="noprint z-40 border-b border-border bg-surface lg:sticky lg:top-0">
        <div className="mx-auto flex max-w-[1500px] flex-wrap items-center gap-3 px-4 py-3 lg:px-8">
          <button type="button" className="row text-xl font-semibold tracking-tight" onClick={() => { go("ask"); }}>
            <Layers className="text-brand" size={24} aria-hidden="true" />
            <span className="max-sm:sr-only">Cephei</span>
          </button>
          <nav aria-label="Pages" className="flex gap-1 md:ml-5">
            {features.home && <PageLink name="Home" icon={House} here={inHome} to="home" />}
            <PageLink name="Ask" icon={SquarePen} here={!inPreview && !inHome && !inWatch && !inBoards} to="ask" />
            {features.boards && <PageLink name="Dashboards" icon={LayoutDashboard} here={inBoards} to="boards" />}
            {/* A section of Home. */}
            {features.watch && !features.home && <PageLink name="Watchlist" icon={Bell} here={inWatch} to="watch" />}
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
          <div className="row">
            {features.history && (
              <button type="button" className="icon" title="Conversation drawer" aria-label="Conversation drawer" onClick={() => { setOpen("drawer"); }}>
                <PanelLeft size={17} aria-hidden="true" />
              </button>
            )}
            {/* The Ask page shows it under the box. */}
            {(inChat || inPreview || inBoards || inHome) && <p className="sub">{me.data_as_of_text}</p>}
          </div>
          <div className="wrap ml-auto">
            {preview && (
              <Seg label="Style" options={["Light", "Dark"]} value={theme === "dark" ? 1 : 0} set={(i) => { setTheme(i === 1 ? "dark" : "light"); }} />
            )}
            {inChat && (
              <>
                {features.history && <SaveButton key={id} id={id} />}
                <button type="button" className="btn" onClick={() => { go("ask"); }}>
                  <Plus size={15} aria-hidden="true" />
                  New chat
                </button>
                {features.evidence && proofs.length > 0 && (
                  <button type="button" className="btn" onClick={() => { setOpen("evidence"); }}>
                    <FileText size={15} aria-hidden="true" />
                    Evidence
                  </button>
                )}
              </>
            )}
            {previews && (
              <button type="button" className="btn" aria-label="Explore" onClick={() => { setOpen("explore"); }}>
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
          ) : inHistory ? (
            <HistoryPage />
          ) : inHome ? (
            <HomeScreen me={me} />
          ) : inWatch ? (
            <WatchPage />
          ) : inBoards ? (
            page === "board" ? <BoardScreen id={id} /> : <BoardsPage />
          ) : (
            <div className={features.history ? "mx-auto grid max-w-[1240px] grid-cols-1 lg:grid-cols-[245px_minmax(0,1fr)] lg:gap-10" : ""}>
              {features.history && (
                <div className="hidden lg:block">
                  <HistoryRail
                    items={rail.list?.items}
                    current={page === "chat" ? id : undefined}
                    open={(to) => { go("chat", to); }}
                    find={() => { setOpen("drawer"); }}
                    openAll={() => { go("history"); }}
                  />
                </div>
              )}
              <div className="min-w-0">
                {inChat ? <Transcript key={id} id={id} turns={chat} /> : old ? <StoredChat key={id} id={id} /> : <StartPage><AskPage me={me} /></StartPage>}
              </div>
            </div>
          )}
        </div>
      </main>
      {open === "drawer" && (
        <Dialog side title="Conversations" close={close}>
          <HistoryPage compact leave={close} />
        </Dialog>
      )}
      {open === "evidence" && proofs.length > 0 && (
        <Dialog wide title="Evidence" close={close}>
          <Evidence turns={proofs} />
        </Dialog>
      )}
      {open === "explore" && previews && (
        <Dialog wide title="Explore the workspace" close={close}>
          <Suspense fallback={<p role="status">Opening…</p>}>
            <previews.List
              open={(where, what) => {
                close();
                go(where, what);
              }}
            />
          </Suspense>
        </Dialog>
      )}
    </>
  );
}
