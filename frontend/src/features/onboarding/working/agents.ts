import type { Schemas } from "../../../api/client";
import { LockKeyhole, FileCheck2, TriangleAlert, Database, ScanLine, Tags, GitMerge, ListTree, Calculator, ChartNoAxesCombined, Equal, type LucideIcon } from "lucide-react";

type Job = Schemas["WorkingStep"];
export const agents: Record<Job, [string, string, LucideIcon, string]> = {
  scan_tables:["Discovery","Collecting table and column names from the catalog.",Database,"Catalog"],
  measure_tables:["Profiling","Measuring row counts and checking how often fields are filled.",ScanLine,"Column scan"],
  personal_data:["Privacy","Identifying sensitive columns so their values can be hidden.",LockKeyhole,"Field mask"],
  data_problems:["Quality","Locating missing values and inconsistent records.",TriangleAlert,"Exceptions"],
  describe:["Naming","Turning technical field names into clear business descriptions.",Tags,"Business terms"],
  joins:["Relationships","Checking which keys connect records across tables.",GitMerge,"Matching keys"],
  levels:["Hierarchy","Grouping related fields into levels of detail.",ListTree,"Group levels"],
  rules:["Rules","Checking which records meet each proposed condition.",FileCheck2,"Conditions"],
  metrics:["Metrics","Combining fields into proposed measures.",Calculator,"Calculation"],
  drivers:["Drivers","Comparing which factors explain changes in the numbers.",ChartNoAxesCombined,"Influence"],
  check_numbers:["Validation","Comparing calculated totals with trusted figures.",Equal,"Comparison"],
};
