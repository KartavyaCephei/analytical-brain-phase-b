/**
 * Review 1 ("Check our understanding"): the user adds their own items.
 * POST /reviews/2/items/{facts|terms|value-meanings|personal-data|data-problems}.
 * Each answers the new card, already Confirmed.
 *
 * The types are local until the contract (openapi.yaml / schema.d.ts) is regenerated;
 * the calls go through the same client (token, sign-in again) as every other call.
 */
import type { Client } from "openapi-fetch";
import { api, unwrap, type Schemas } from "./client";

export type FactType =
  | "industry"
  | "offering"
  | "segment"
  | "channel"
  | "fiscal_year"
  | "currency"
  | "geography"
  | "customer_type";
export type PiiClass =
  | "phone"
  | "email"
  | "national_id"
  | "tax_id"
  | "dob"
  | "address"
  | "name"
  | "bank"
  | "free_text_pii";
export type PiiActionValue = "hide" | "mask" | "allow_aggregate_only" | "allow";
export type SeverityValue = "critical" | "warning" | "info";

export type NewFact = { fact_type: FactType; value: string };
export type NewTerm = { term: string; definition: string; synonyms?: string[] };
export type NewValueMeaning = { field_id: string; value: string; meaning: string };
export type NewPersonalData = { field_id: string; pii_class: PiiClass; action: PiiActionValue };
export type NewDataProblem = {
  description: string;
  severity?: SeverityValue;
  field_id?: string | null;
  dataset_id?: string | null;
};

type Card = Schemas["ReviewCard"];
type NoParams = { query?: never; header?: never; path?: never; cookie?: never };
type Json<T> = { content: { "application/json": T } };
type Post<Body> = {
  parameters: NoParams;
  post: { parameters: NoParams; requestBody: Json<Body>; responses: { 201: Json<Card> } };
};

type ItemPaths = {
  "/reviews/2/items/facts": Post<NewFact>;
  "/reviews/2/items/terms": Post<NewTerm>;
  "/reviews/2/items/value-meanings": Post<NewValueMeaning>;
  "/reviews/2/items/personal-data": Post<NewPersonalData>;
  "/reviews/2/items/data-problems": Post<NewDataProblem>;
};

const items = api as unknown as Client<ItemPaths>;

export function addFact(body: NewFact): Promise<Card> {
  return unwrap(items.POST("/reviews/2/items/facts", { body }));
}

export function addTerm(body: NewTerm): Promise<Card> {
  return unwrap(items.POST("/reviews/2/items/terms", { body }));
}

export function addValueMeaning(body: NewValueMeaning): Promise<Card> {
  return unwrap(items.POST("/reviews/2/items/value-meanings", { body }));
}

export function addPersonalData(body: NewPersonalData): Promise<Card> {
  return unwrap(items.POST("/reviews/2/items/personal-data", { body }));
}

export function addDataProblem(body: NewDataProblem): Promise<Card> {
  return unwrap(items.POST("/reviews/2/items/data-problems", { body }));
}
