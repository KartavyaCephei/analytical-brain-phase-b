/** The read-only user script shown in the setup guide and when write access is found. */

const IDENTIFIER = /^[A-Za-z_][A-Za-z0-9_$]*$/;

/** The database name from the form when it is a plain name, else a placeholder. */
export function postgresReadOnlyScript(database: string): string {
  const db = IDENTIFIER.test(database.trim())
    ? database.trim()
    : "your_database";
  return [
    "CREATE USER analytics_readonly WITH PASSWORD 'choose-a-strong-password';",
    `GRANT CONNECT ON DATABASE ${db} TO analytics_readonly;`,
    "GRANT USAGE ON SCHEMA public TO analytics_readonly;",
    "GRANT SELECT ON ALL TABLES IN SCHEMA public TO analytics_readonly;",
    "ALTER DEFAULT PRIVILEGES IN SCHEMA public GRANT SELECT ON TABLES TO analytics_readonly;",
  ].join("\n");
}
