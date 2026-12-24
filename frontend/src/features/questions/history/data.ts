import { useEffect, useState } from "react";
import { useInfiniteQuery, useMutation, useQueryClient } from "@tanstack/react-query";
import { api } from "../../../api/client";
import { setSaved, useChats } from "../ask/chats";
import { features } from "../shell/features";

const LIST = "conversations";

/** The list of the server, newest first, page by page (CNV-8). */
export function useConversations(find: { q: string; saved: boolean }) {
  const { data, error, refetch, fetchNextPage } = useInfiniteQuery({
    queryKey: [LIST, find.q, find.saved],
    queryFn: ({ pageParam }) => api.conversations({ ...find, ...(pageParam ? { cursor: pageParam } : {}) }),
    initialPageParam: "",
    getNextPageParam: (last) => last.next_cursor,
    enabled: features.history,
    retry: false,
  });
  const list = data && { items: data.pages.flatMap((p) => p.items ?? []), next_cursor: data.pages.at(-1)?.next_cursor ?? null };
  return { list, error, again: () => void refetch(), more: () => void fetchNextPage() };
}

/** The lists are read again when a new answer has arrived. */
export function useListsFollowAnswers() {
  const client = useQueryClient();
  const answers = useChats((s) => Object.values(s.chats).reduce((n, turns) => n + turns.filter((t) => t.response && t.seq === undefined).length, 0));
  useEffect(() => {
    if (answers > 0) void client.invalidateQueries({ queryKey: [LIST] });
  }, [answers, client]);
}

export function useSave() {
  const client = useQueryClient();
  return useMutation({
    mutationFn: (to: { id: string; saved: boolean }) => api.save(to.id, to.saved),
    onSuccess: ({ saved }, { id }) => {
      setSaved(id, saved);
      return client.invalidateQueries({ queryKey: [LIST] });
    },
  });
}

/** The text after the user has stopped typing. */
export function useSettled(text: string, ms = 300): string {
  const [settled, set] = useState(text);
  useEffect(() => {
    const timer = setTimeout(() => {
      set(text);
    }, ms);
    return () => {
      clearTimeout(timer);
    };
  }, [text, ms]);
  return settled;
}
