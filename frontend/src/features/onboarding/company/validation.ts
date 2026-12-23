export type CompanyErrors = { name?: string; website?: string };

/** Same rules as the API (SaveCompanyRequest, normalise_website): checked as the user types. */
export function validateCompany(name: string, website: string): CompanyErrors {
  const errors: CompanyErrors = {};
  const trimmedName = name.trim();
  if (trimmedName === "") errors.name = "Enter your company name.";
  else if (trimmedName.length < 2 || trimmedName.length > 100) errors.name = "Use 2 to 100 characters.";

  const site = website.trim();
  if (site === "") {
    errors.website = "Enter your company website.";
  } else {
    const withScheme = site.includes("://") ? site : `https://${site}`;
    let valid = !/\s/.test(site);
    if (valid) {
      try {
        const url = new URL(withScheme);
        valid = (url.protocol === "https:" || url.protocol === "http:") && url.hostname.includes(".");
      } catch {
        valid = false;
      }
    }
    if (!valid) errors.website = "Enter a web address like acme.com.";
  }
  return errors;
}
