/**
 * Review 3: the user adds, edits and removes joins ("How tables connect") and levels.
 * POST/PUT/DELETE /model/joins and /model/hierarchies. Structured definitions only:
 * two columns and how rows match, or a name and its levels (top first). Never SQL.
 *
 * The types are local until the contract (openapi.yaml / schema.d.ts) is regenerated;
 * the calls go through the same client (token, sign-in again) as every other call.
 */
import type { Client } from "openapi-fetch";
import { api, unwrap, type Schemas } from "./client";

export type Cardinality = "many_to_one" | "one_to_one" | "one_to_many" | "many_to_many";
export type JoinType = "left" | "inner";

export type JoinDraft = {
  from_field_id: string;
  to_field_id: string;
  join_type: JoinType;
  cardinality: Cardinality;
};

export type LevelDraft = { name: string; field_id: string };
export type HierarchyDraft = { name: string; kind?: string | null; levels: LevelDraft[] };

type NoParams = { query?: never; header?: never; path?: never; cookie?: never };
type IdParams = { query?: never; header?: never; path: { id: string }; cookie?: never };
type Json<T> = { content: { "application/json": T } };
type Op<P, Body, Status extends number, Res> = {
  parameters: P;
  requestBody: Json<Body>;
  responses: Record<Status, Json<Res>>;
};
type DeleteOp = {
  parameters: IdParams;
  requestBody?: never;
  responses: { 204: { content?: never } };
};

type EditPaths = {
  "/model/joins": {
    parameters: NoParams;
    post: Op<NoParams, JoinDraft, 201, Schemas["ModelJoin"]>;
  };
  "/model/joins/{id}": {
    parameters: IdParams;
    put: Op<IdParams, JoinDraft, 200, Schemas["ModelJoin"]>;
    delete: DeleteOp;
  };
  "/model/hierarchies": {
    parameters: NoParams;
    post: Op<NoParams, HierarchyDraft, 201, Schemas["ModelHierarchy"]>;
  };
  "/model/hierarchies/{id}": {
    parameters: IdParams;
    put: Op<IdParams, HierarchyDraft, 200, Schemas["ModelHierarchy"]>;
    delete: DeleteOp;
  };
};

const edits = api as unknown as Client<EditPaths>;

/** Add (no id) or edit a join; the user's own join is saved as Confirmed. */
export function saveJoin(id: string | null, body: JoinDraft): Promise<Schemas["ModelJoin"]> {
  return id === null
    ? unwrap(edits.POST("/model/joins", { body }))
    : unwrap(edits.PUT("/model/joins/{id}", { params: { path: { id } }, body }));
}

/** Add (no id) or edit a set of levels, in the order given (top first). */
export function saveHierarchy(id: string | null, body: HierarchyDraft): Promise<Schemas["ModelHierarchy"]> {
  return id === null
    ? unwrap(edits.POST("/model/hierarchies", { body }))
    : unwrap(edits.PUT("/model/hierarchies/{id}", { params: { path: { id } }, body }));
}

async function noContent(call: Promise<{ error?: unknown; response: Response }>): Promise<void> {
  await unwrap(call.then((r) => ({ ...r, data: r.response.ok ? true : undefined })));
}

/** Remove a join (hidden from the list; kept for the audit trail). */
export function removeJoin(id: string): Promise<void> {
  return noContent(edits.DELETE("/model/joins/{id}", { params: { path: { id } } }));
}

/** Remove a set of levels (hidden from the list; kept for the audit trail). */
export function removeHierarchy(id: string): Promise<void> {
  return noContent(edits.DELETE("/model/hierarchies/{id}", { params: { path: { id } } }));
}
