import { useEffect, useState, type ReactNode } from "react";
import { useQuery } from "@tanstack/react-query";
import { api } from "../../../api/client";
import { features } from "../shell/features";

const noScreen = () => location.hash.length < 2;

/** DSH-6: when the address has no screen, the start page of the user opens; without one, or after a failure, `children`. */
export function StartPage({ children }: { children: ReactNode }) {
  const [wanted] = useState(() => features.boards && noScreen());
  const { data, isPending } = useQuery({ queryKey: ["boards"], queryFn: api.boards, retry: false, enabled: wanted });
  const start = data?.boards.find((b) => b.start_page)?.board_id;
  useEffect(() => {
    // Not when another page was opened in the meantime. "replace": Back does not return to an address without a screen.
    if (wanted && start && noScreen()) location.replace("#board/" + start);
  }, [wanted, start]);
  return wanted && noScreen() && (isPending || start) ? (
    <p role="status" className="sub">
      Opening…
    </p>
  ) : (
    children
  );
}
