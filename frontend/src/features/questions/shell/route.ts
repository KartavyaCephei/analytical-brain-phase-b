import { useSyncExternalStore } from "react";

/** Routing is by hash (BLD-5): #ask, #chat/<conversation id>, #case/<case id>, #home, ... */
export type Route = { page: string; id: string };

function read(): Route {
  const [page = "", id = ""] = location.hash.slice(1).split("/");
  return { page: page || "ask", id };
}
let current = read();
function subscribe(changed: () => void) {
  const listen = () => {
    current = read();
    changed();
  };
  window.addEventListener("hashchange", listen);
  return () => {
    window.removeEventListener("hashchange", listen);
  };
}
function snapshot() {
  const now = read();
  if (now.page !== current.page || now.id !== current.id) current = now;
  return current;
}

export const useRoute = () => useSyncExternalStore(subscribe, snapshot);

export function go(page: string, id = "") {
  location.hash = "#" + page + (id ? "/" + id : "");
}
