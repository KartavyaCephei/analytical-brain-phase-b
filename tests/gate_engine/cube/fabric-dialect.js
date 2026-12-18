import { DateTime } from "luxon";
import compilerPackage from "@cubejs-backend/schema-compiler";

const { MssqlQuery } = compilerPackage;

// Engine gate copy of the earlier Cephei Fabric dialect (logic unchanged; comments made client-neutral).
// 1. Week: Cube buckets a SQL Server week as dateadd(week, DATEDIFF(week, 0, d), 0). DATEDIFF(week, ...)
//    counts Sunday boundaries, while the bucket is labelled with its Monday, so Sundays land in the next
//    week. The override shifts by one day: Monday-to-Sunday weeks. NOTE (gate finding): the week start
//    is hard-coded here; in the product it must be a tenant setting.
// 2. Fabric rejects the hint `OPTION (MAXRECURSION 0)` that Cube appends to queries with CTEs
//    (error 15874). No Cube CTE is recursive, so the hint is dropped; a template change fails loudly.
// 3. Date filters are cast to DATETIME2, not DATETIMEOFFSET, so Fabric can use segment elimination.
const MAXRECURSION_HINT = "{% if ctes %}\nOPTION (MAXRECURSION 0){% endif %}";

export class FabricIsoWeekQuery extends MssqlQuery {
  timeStampCast(value) {
    return `CAST(${value} AS DATETIME2)`;
  }

  // Skip the per-row zone shift when the offset is zero (same result, less work).
  convertTz(field) {
    if (
      !this.useNamedTimezones &&
      DateTime.now().setZone(this.timezone).offset === 0
    )
      return field;
    return super.convertTz(field);
  }

  timeGroupedColumn(granularity, dimension) {
    if (granularity === "week")
      return `dateadd(week, DATEDIFF(week, 0, dateadd(day, -1, ${dimension})), 0)`;
    return super.timeGroupedColumn(granularity, dimension);
  }

  sqlTemplates() {
    const templates = super.sqlTemplates();
    const select = templates.statements.select;
    if (select.includes("MAXRECURSION")) {
      if (!select.includes(MAXRECURSION_HINT))
        throw new Error(
          "Cube's MSSQL select template changed: review the Fabric MAXRECURSION override",
        );
      templates.statements.select = select.replace(MAXRECURSION_HINT, "");
    }
    return templates;
  }
}
