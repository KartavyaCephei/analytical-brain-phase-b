/** Sign-in calls and the signed-in user (B1.7), all through the typed client. */
import { useQuery, useQueryClient } from "@tanstack/react-query";
import { useCallback } from "react";
import { can, type Permission } from "../features/auth/permissions";
import { useAuth } from "../state/auth";
import { api, unwrap, type Schemas } from "./client";

export const meKey = ["me"] as const;

/** Who is signed in. In the backend's local "stub" mode this works without a token. */
export function useMe() {
  return useQuery({
    queryKey: meKey,
    queryFn: () => unwrap(api.GET("/me")),
    staleTime: Infinity,
  });
}

/** Whether the signed-in user's role may do this (false until /me has loaded). */
export function useCan(permission: Permission): boolean {
  const { data } = useMe();
  return data !== undefined && can(data.role, permission);
}

export function login(body: Schemas["LoginRequest"]) {
  return unwrap(api.POST("/auth/login", { body }));
}

export function acceptInvite(body: Schemas["AcceptInviteRequest"]) {
  return unwrap(api.POST("/auth/invites/accept", { body }));
}

/** Keep the new token and user; `fresh` also drops what an earlier user had loaded. */
export function useCompleteSignIn() {
  const queryClient = useQueryClient();
  const signIn = useAuth((s) => s.signIn);
  return useCallback(
    (response: Schemas["LoginResponse"], { fresh }: { fresh: boolean }) => {
      if (fresh) queryClient.clear();
      signIn(response);
      queryClient.setQueryData(meKey, response.user);
    },
    [queryClient, signIn],
  );
}

/** Sign out: tell the backend (it is stateless, so a failure changes nothing), then forget. */
export function useSignOut() {
  const queryClient = useQueryClient();
  const signOut = useAuth((s) => s.signOut);
  return useCallback(async () => {
    try {
      await api.POST("/auth/logout");
    } catch {
      // Offline: the token is dropped below anyway.
    }
    signOut();
    queryClient.clear();
  }, [queryClient, signOut]);
}
