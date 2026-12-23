import { ChevronDown, LogOut, UserPlus, type LucideIcon } from "lucide-react";
import { useEffect, useId, useRef, useState, type KeyboardEvent } from "react";
import { useNavigate } from "react-router";
import { useMe, useSignOut } from "../api/auth";
import { ROLE_LABEL } from "../features/auth/permissions";

/** "dev@localhost.test" → "DE"; "anna.lee@x.com" → "AL". */
function initialsOf(email: string): string {
  const name = email.split("@")[0] ?? "";
  const parts = name.split(/[._-]+/).filter((p) => p !== "");
  const letters = parts.length >= 2 ? `${parts[0]?.[0] ?? ""}${parts[1]?.[0] ?? ""}` : name.slice(0, 2);
  return letters.toUpperCase();
}

type Item = { key: string; label: string; Icon: LucideIcon; hint?: string; onSelect?: () => void };

/** Top bar user menu (spec section 4): who is signed in, invite a colleague, sign out. */
export function UserMenu() {
  const { data: me } = useMe();
  const navigate = useNavigate();
  const signOut = useSignOut();
  const menuId = useId();
  const hintId = useId();
  const [open, setOpen] = useState(false);
  const rootRef = useRef<HTMLDivElement>(null);
  const buttonRef = useRef<HTMLButtonElement>(null);
  const itemRefs = useRef<(HTMLButtonElement | null)[]>([]);
  const [focusIndex, setFocusIndex] = useState<number | null>(null);

  const items: Item[] = [
    { key: "invite", label: "Invite a colleague", Icon: UserPlus, hint: "Coming soon" },
    {
      key: "sign-out",
      label: "Sign out",
      Icon: LogOut,
      onSelect: () => {
        void (async () => {
          await signOut();
          await navigate("/sign-in");
        })();
      },
    },
  ];

  useEffect(() => {
    if (open && focusIndex !== null) itemRefs.current[focusIndex]?.focus();
  }, [open, focusIndex]);

  useEffect(() => {
    if (!open) return;
    const onPointer = (event: PointerEvent) => {
      if (event.target instanceof Node && rootRef.current?.contains(event.target) !== true) setOpen(false);
    };
    document.addEventListener("pointerdown", onPointer);
    return () => {
      document.removeEventListener("pointerdown", onPointer);
    };
  }, [open]);

  if (me === undefined) return null;

  const openAt = (index: number) => {
    setOpen(true);
    setFocusIndex(index);
  };
  const close = (returnFocus: boolean) => {
    setOpen(false);
    setFocusIndex(null);
    if (returnFocus) buttonRef.current?.focus();
  };

  const onButtonKeyDown = (event: KeyboardEvent<HTMLButtonElement>) => {
    if (event.key === "ArrowDown") {
      event.preventDefault();
      openAt(0);
    } else if (event.key === "ArrowUp") {
      event.preventDefault();
      openAt(items.length - 1);
    }
  };

  const onMenuKeyDown = (event: KeyboardEvent<HTMLDivElement>) => {
    const current = focusIndex ?? 0;
    const move: Record<string, number> = {
      ArrowDown: (current + 1) % items.length,
      ArrowUp: (current - 1 + items.length) % items.length,
      Home: 0,
      End: items.length - 1,
    };
    const next = move[event.key];
    if (next !== undefined) {
      event.preventDefault();
      setFocusIndex(next);
    } else if (event.key === "Escape") {
      event.preventDefault();
      close(true);
    } else if (event.key === "Tab") {
      close(false);
    }
  };

  return (
    <div ref={rootRef} className="relative">
      <button
        ref={buttonRef}
        type="button"
        aria-haspopup="menu"
        aria-expanded={open}
        aria-controls={open ? menuId : undefined}
        onClick={() => {
          if (open) close(false);
          else openAt(0);
        }}
        onKeyDown={onButtonKeyDown}
        className="group inline-flex h-10 items-center gap-1.5 rounded-full text-sm text-text-2"
      >
        <span
          aria-hidden="true"
          className="inline-flex size-10 items-center justify-center rounded-full bg-brand text-[13px] font-semibold tracking-wide text-surface transition-transform duration-200 group-hover:scale-105"
        >
          {initialsOf(me.email)}
        </span>
        <span className="sr-only">Account menu: </span>
        <span className="sr-only">{me.email}</span>
        <ChevronDown
          aria-hidden="true"
          className={`size-4 shrink-0 text-muted transition-transform duration-200 ${open ? "rotate-180" : ""}`}
          strokeWidth={1.75}
        />
      </button>
      {open && (
        <div
          id={menuId}
          role="menu"
          aria-label="Account"
          onKeyDown={onMenuKeyDown}
          className="absolute right-0 z-30 mt-2 w-72 origin-top-right animate-rise rounded-card border border-border bg-surface py-1.5 shadow-lift"
        >
          <div className="border-b border-border px-3 py-2.5" role="none">
            <p className="text-xs text-muted">Signed in as</p>
            <p className="truncate text-sm font-medium text-text">{me.email}</p>
            <p className="text-xs text-muted">{ROLE_LABEL[me.role]}</p>
          </div>
          {items.map((item, index) => {
            const disabled = item.onSelect === undefined;
            return (
              <button
                key={item.key}
                ref={(node) => {
                  itemRefs.current[index] = node;
                }}
                type="button"
                role="menuitem"
                tabIndex={-1}
                aria-label={item.label}
                aria-disabled={disabled || undefined}
                aria-describedby={item.hint !== undefined ? hintId : undefined}
                onClick={() => {
                  if (item.onSelect === undefined) return;
                  close(false);
                  item.onSelect();
                }}
                onFocus={() => {
                  setFocusIndex(index);
                }}
                className={`flex w-full items-center gap-2.5 px-3 py-2 text-left text-sm focus:bg-brand-soft focus:outline-none ${
                  disabled ? "cursor-not-allowed text-faint" : "text-text-2 hover:bg-hover"
                }`}
              >
                <item.Icon aria-hidden="true" className="size-4 shrink-0" strokeWidth={1.75} />
                <span className="flex-1 whitespace-nowrap">{item.label}</span>
                {item.hint !== undefined && (
                  <span id={hintId} className="shrink-0 rounded-full bg-hover px-2 py-0.5 text-xs text-muted">
                    {item.hint}
                  </span>
                )}
              </button>
            );
          })}
        </div>
      )}
    </div>
  );
}
