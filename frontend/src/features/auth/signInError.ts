import { ApiError } from "../../api/client";

export const WRONG_LOGIN = "That email and password don't match.";
export const SIGN_IN_UNAVAILABLE = "Sign-in isn't available right now. Try again later.";

/** What the sign-in form says when POST /auth/login fails (one message for any wrong login). */
export function signInErrorText(error: unknown): string {
  if (error instanceof ApiError) {
    if (error.isNetwork) return "We couldn't reach the server. Check your connection and try again.";
    if (error.status === 401 || error.status === 422) return WRONG_LOGIN;
    if (error.status === 503) return SIGN_IN_UNAVAILABLE;
  }
  return "Something went wrong. Please try again in a minute.";
}
