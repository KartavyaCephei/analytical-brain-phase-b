/** Preview screens for answers that are not a normal result. One entry per case. */
export const cases = [
  { id: "question-back", no: 1, group: "states", title: "Question back to you" },
  { id: "cannot-answer", no: 2, group: "states", title: "Cannot answer" },
  { id: "no-data", no: 3, group: "states", title: "No data found" },
  { id: "partial", no: 4, group: "states", title: "Only a part found" },
  { id: "error", no: 5, group: "states", title: "Error" },
  { id: "no-access", no: 6, group: "states", title: "No access" },
  { id: "several-answers", no: 7, group: "states", title: "Several answers" },
  { id: "text-left-out", no: 8, group: "states", title: "Text left out" },
  { id: "notes", no: 9, group: "states", title: "Notes on the answer" },
  { id: "old-data", no: 10, group: "states", title: "Old data warning" },
  { id: "feedback", no: 11, group: "states", title: "Correct or wrong" },
  { id: "blocks", no: 12, group: "states", title: "One block loading or failed" },
  { id: "no-number", no: 13, group: "states", title: "Answers without a number" },
  { id: "data-problem", no: 14, group: "results", title: "Data problem" },
  { id: "target", no: 15, group: "results", title: "Better or worse than target" },
  { id: "no-target", no: 16, group: "results", title: "No matching target" },
  { id: "rules", no: 17, group: "results", title: "Business rules in words" },
  { id: "masked", no: 18, group: "results", title: "Masked values" },
  { id: "small-groups", no: 19, group: "results", title: "Small groups" },
  { id: "level-down", no: 20, group: "results", title: "One level down" },
  { id: "notice", no: 21, group: "results", title: "Dated notice" },
] as const;
export type CaseId = (typeof cases)[number]["id"];
export const caseHash = (id: CaseId) => "#case/" + id;
