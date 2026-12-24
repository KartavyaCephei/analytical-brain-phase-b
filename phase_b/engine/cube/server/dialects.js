// Per-tenant dialect classes: the tenant calendar week start reaches the generated SQL (spec 7, B8).
// Cube's own week bucket starts on Monday (Postgres date_trunc('week')); on T-SQL the stock bucket is
// not a Monday week either. Both are replaced by one rule: shift the date by k days, bucket, shift back.
//   k = (7 - index(week_start)) % 7, with mon = 0 ... sun = 6.   (sun -> k = 1, mon -> k = 0)
// Fabric differences kept from the gate dialect: DATETIME2 casts, no MAXRECURSION hint.
import compilerPackage from "@cubejs-backend/schema-compiler";

const { PostgresQuery, MssqlQuery } = compilerPackage;
const DAYS = ["mon", "tue", "wed", "thu", "fri", "sat", "sun"];
const MAXRECURSION_HINT = "{% if ctes %}\nOPTION (MAXRECURSION 0){% endif %}";

export function weekShift(weekStart) {
  const i = DAYS.indexOf(weekStart);
  if (i < 0) throw new Error(`week_start must be one of ${DAYS.join(",")}`);
  return (7 - i) % 7;
}

// The filter templates of Cube, with another form of the bounds for a date column: its SQL ends with `end`.
function withDateBounds(templates, end, bound) {
  for (const name of ["time_range_filter", "time_not_in_range_filter", "gt", "gte", "lt", "lte"]) {
    const stock = templates.filters[name];
    const local = stock.replace(/\{\{ (from_timestamp|to_timestamp|param) \}\}/g, (p) => bound(p));
    if (local === stock) throw new Error(`Cube's filter template ${name} changed: review the date columns`);
    templates.filters[name] = `{% if column is endingwith('${end}') %}${local}{% else %}${stock}{% endif %}`;
  }
  return templates;
}

const cache = new Map();

export function dialectFor(dbType, weekStart) {
  const k = weekShift(weekStart);
  const key = `${dbType}:${weekStart}`;
  if (cache.has(key)) return cache.get(key);
  let cls;
  if (dbType === "postgres") {
    cls = class extends PostgresQuery {
      // A date has no time zone. The stock SQL compares and groups it as timestamptz: the server would read the date in
      // its own zone and could move it to another day. translate.py writes a date column as "(...)::date"; a column with
      // an exact time keeps the stock conversion.
      convertTz(field) {
        return field.endsWith("::date") ? `(${field})::timestamp` : super.convertTz(field);
      }
      sqlTemplates() {
        // A bound is midnight in the zone of the query, sent as an instant: back to that midnight, without a zone.
        return withDateBounds(super.sqlTemplates(), "::date", (p) => `(${p} AT TIME ZONE '${this.timezone}')`);
      }
      timeGroupedColumn(granularity, dimension) {
        if (granularity === "week" && k !== 0) {
          return `(date_trunc('week', ${dimension} + interval '${k} day') - interval '${k} day')`;
        }
        return super.timeGroupedColumn(granularity, dimension);
      }
    };
  } else if (dbType === "mssql") {
    cls = class extends MssqlQuery {
      constructor(compilers, options) {
        super(compilers, options);
        this.useNamedTimezones = true; // a fixed offset is the one of today: wrong on the other side of a clock change
      }
      timeStampCast(value) {
        return `CAST(${value} AS DATETIME2)`;
      }
      convertTz(field) {
        // a date has no time zone: translate.py writes it as "CAST(... AS DATE)" where a model has exact times too
        if (this.timezone === "UTC" || field.endsWith(" AS DATE)")) return field;
        return super.convertTz(field); // a zone without a Windows name throws: client.py gives it its code
      }
      // T-SQL: DATEDIFF(week, 0, x) counts Sunday boundaries and dateadd(week, n, 0) is labelled with a Monday.
      // Shift x by s days so that the wanted start day falls on the Sunday boundary, then shift the label back.
      timeGroupedColumn(granularity, dimension) {
        if (granularity === "week") {
          const s = (6 - DAYS.indexOf(weekStart)) % 7;
          return `dateadd(day, ${-1 - s}, dateadd(week, DATEDIFF(week, 0, dateadd(day, ${s}, ${dimension})), 0))`;
        }
        return super.timeGroupedColumn(granularity, dimension);
      }
      sqlTemplates() {
        const templates = super.sqlTemplates();
        const select = templates.statements.select;
        if (select.includes("MAXRECURSION")) {
          if (!select.includes(MAXRECURSION_HINT)) throw new Error("Cube's MSSQL select template changed: review the MAXRECURSION override");
          templates.statements.select = select.replace(MAXRECURSION_HINT, "");
        }
        // as for Postgres; for a UTC client the bounds already are that midnight
        return this.timezone === "UTC" ? templates : withDateBounds(templates, " AS DATE)", (p) => super.convertTz(p));
      }
    };
  } else {
    return undefined;
  }
  cache.set(key, cls);
  return cls;
}
