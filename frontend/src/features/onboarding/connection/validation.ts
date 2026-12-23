/** Screen 2 field rules, checked before anything is sent. */
export type Fields = {
  host: string;
  port: string;
  database: string;
  username: string;
  password: string;
  /** Microsoft Fabric (service principal) only. */
  tenantId: string;
  clientId: string;
  clientSecret: string;
};
export type FieldErrors = Partial<Record<keyof Fields, string>>;

export const EMPTY_FIELDS: Fields = {
  host: "",
  port: "5432",
  database: "",
  username: "",
  password: "",
  tenantId: "",
  clientId: "",
  clientSecret: "",
};

const GUID = /^[0-9a-f]{8}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{12}$/i;

function validateFabric(fields: Fields): FieldErrors {
  const errors: FieldErrors = {};
  if (fields.host.trim() === "") {
    errors.host =
      "Enter the SQL connection string, for example xxxx.datawarehouse.fabric.microsoft.com.";
  }
  if (fields.database.trim() === "")
    errors.database = "Enter the warehouse name.";
  const guid = (
    value: string,
    empty: string,
    bad: string,
  ): string | undefined =>
    value.trim() === "" ? empty : GUID.test(value.trim()) ? undefined : bad;
  const tenant = guid(
    fields.tenantId,
    "Enter the tenant ID.",
    "The tenant ID looks like 11111111-2222-3333-4444-555555555555.",
  );
  if (tenant !== undefined) errors.tenantId = tenant;
  const client = guid(
    fields.clientId,
    "Enter the client ID.",
    "The client ID looks like 11111111-2222-3333-4444-555555555555.",
  );
  if (client !== undefined) errors.clientId = client;
  if (fields.clientSecret === "")
    errors.clientSecret = "Enter the client secret.";
  return errors;
}

export function validateConnection(
  fields: Fields,
  engine = "postgres",
): FieldErrors {
  if (engine === "fabric") return validateFabric(fields);
  const errors: FieldErrors = {};
  if (fields.host.trim() === "")
    errors.host = "Enter the server address, for example db.company.com.";
  const port = Number(fields.port);
  if (!/^\d+$/.test(fields.port.trim()) || port < 1 || port > 65535) {
    errors.port = "Use a port number between 1 and 65535.";
  }
  if (fields.database.trim() === "")
    errors.database = "Enter the database name.";
  if (fields.username.trim() === "") errors.username = "Enter the username.";
  if (fields.password === "") errors.password = "Enter the password.";
  return errors;
}
