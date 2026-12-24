/** A token in the form of the real one. Nothing checks its signature here. */
export function tokenOf(user: string, tenant = "tenant_a", more: object = {}) {
  const part = (x: object) => btoa(String.fromCharCode(...new TextEncoder().encode(JSON.stringify(x)))).replace(/\+/g, "-").replace(/\//g, "_").replace(/=+$/, "");
  return [part({ alg: "RS256" }), part({ sub: user, tenant_id: tenant, ...more }), "signature"].join(".");
}
