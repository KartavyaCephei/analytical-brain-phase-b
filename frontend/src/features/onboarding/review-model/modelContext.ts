import { createContext, useContext } from "react";
import type { Schemas } from "../../../api/client";
import type { CardAction } from "../../../api/onboarding";

type Card = Schemas["ReviewCard"];
type ReviewState = Schemas["ReviewState"];

/** A model item (metric, rule, connection, chain of levels, driver) and its Review 3 card. */
export type ModelItem = { id: string; card_id: string | null; review_state: ReviewState };

type BaseContext = {
  /** Data owners and admins see technical names in small grey text; business reviewers don't. */
  showTechnical: boolean;
  canEditMetrics: boolean;
  canEditRules: boolean;
  /** Confirm connections and levels. */
  canReview: boolean;
  /** A short note (toast), e.g. for a change that is kept on this page only. */
  notAvailable: (message: string) => void;
};

/** Review 3 card actions on model items (B4.4). */
export type CardContext = {
  /** The item's Review 3 card: by card_id, else the card whose object_id is the item. */
  cardFor: (item: ModelItem) => Card | undefined;
  /** The item's review state: its card's status when it has one (actions show at once). */
  stateOf: (item: ModelItem) => ReviewState;
  /** The user's role may act on this card now (the review is open, the tab is theirs). */
  canActOn: (card: Card) => boolean;
  /** PATCH /cards/{id}: confirm, edit, reject, answer, undo (saved in the background). */
  act: (cardId: string, body: CardAction) => void;
};

/** The card parts are optional, so a panel can be rendered with only the base values. */
export type ModelContextValue = BaseContext & Partial<CardContext>;
export type FullModelContext = BaseContext & CardContext;

const NO_CARDS: CardContext = {
  cardFor: () => undefined,
  stateOf: (item) => item.review_state,
  canActOn: () => false,
  act: () => undefined,
};

export const ModelContext = createContext<ModelContextValue>({
  showTechnical: false,
  canEditMetrics: false,
  canEditRules: false,
  canReview: false,
  notAvailable: () => undefined,
});

export function useModel(): FullModelContext {
  const value = useContext(ModelContext);
  return {
    ...value,
    cardFor: value.cardFor ?? NO_CARDS.cardFor,
    stateOf: value.stateOf ?? NO_CARDS.stateOf,
    canActOn: value.canActOn ?? NO_CARDS.canActOn,
    act: value.act ?? NO_CARDS.act,
  };
}
