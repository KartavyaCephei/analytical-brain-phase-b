/** Calls for Screen 6 (Check the numbers): the checks and publishing. */
import { api, unwrap, type Schemas } from "./client";
import { fetchAllPages } from "./model";

export type ValidationResults = { items: Schemas["NumberCheck"][]; canPublish: boolean };

/** Every check (all pages) and whether the model can be published. */
export async function fetchValidationResults(): Promise<ValidationResults> {
  let canPublish = false;
  const items = await fetchAllPages(async (offset, limit) => {
    const page = await unwrap(api.GET("/validation/results", { params: { query: { offset, limit } } }));
    canPublish = page.can_publish;
    return page;
  });
  return { items, canPublish };
}

export function publishModel() {
  return unwrap(api.POST("/onboarding/publish"));
}
