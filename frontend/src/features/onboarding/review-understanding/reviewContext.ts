import { createContext, useContext } from "react";
import type { CardAction } from "../../../api/onboarding";
import type { Card } from "./cards";

/** What every card on Screen 4 needs to know about the user and the review. */
export type ReviewContextValue = {
  /** Technical names (dbo.table.column): data owners and admins only (spec 5.1). */
  showTechnical: boolean;
  /** Submitted (read-only, "Request a change") or a viewer. */
  readOnly: boolean;
  submitted: boolean;
  /** The user's role may act on this card's tab. */
  canAct: (card: Card) => boolean;
  /** "Show" for personal data: data owners and admins only. */
  canShowPersonal: boolean;
  act: (id: string, body: CardAction) => void;
  openEvidence: (card: Card) => void;
  requestChange: (card: Card, reason: string) => Promise<boolean>;
  /** Bulk selection (browse mode). */
  isSelected: (id: string) => boolean;
  toggleSelected: (id: string) => void;
  /** Review 2: confirm every open column of a table in one go (undo together). */
  confirmColumns?: (table: Card) => void;
};

export const ReviewContext = createContext<ReviewContextValue | null>(null);

export function useReview(): ReviewContextValue {
  const value = useContext(ReviewContext);
  if (value === null) throw new Error("useReview() needs a <ReviewContext> provider.");
  return value;
}
