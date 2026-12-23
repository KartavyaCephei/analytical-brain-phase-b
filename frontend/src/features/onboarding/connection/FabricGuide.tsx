/** Read-only set-up for Microsoft Fabric (Playbook "Fabric connection"): shown in the guide and in the fix steps. */
export function FabricReadOnlySteps() {
  return (
    <ol className="ml-5 list-decimal space-y-1">
      <li>
        In Microsoft Entra ID, create an app registration (a service principal)
        and a client secret. Note its tenant ID, client ID and the secret.
      </li>
      <li>
        In the Fabric admin portal, turn on the tenant setting that lets service
        principals use Fabric APIs, for the group this principal belongs to.
      </li>
      <li>
        Share only the warehouse with the service principal, with read access.
        Do not add it to the workspace.
      </li>
      <li>
        Give it no workspace role. Admin, Member or Contributor can write to
        the warehouse whatever else you grant.
      </li>
      <li>
        Enter the warehouse&apos;s SQL connection string, the warehouse name and
        the three values above here.
      </li>
    </ol>
  );
}
