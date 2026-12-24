import type { Schemas } from "../api/client";

export const me: Schemas["MeReply"] = {
  user_id: "user-1",
  client_name: "Example Stores",
  area_label: "Sales",
  onboarding_url: "https://onboarding.example.test/",
  data_as_of_text: "Data up to 30 November 2026",
  locale: "en-GB",
  timezone: "Europe/Berlin",
  today_text: "20 December 2026",
  can_view_sql: true,
  default_area: "sales",
  areas: [{ name: "sales", label: "Sales" }],
  examples: [{ question: "Net sales by region" }, { question: "Net sales over time" }, { question: "Orders by region" }],
};
