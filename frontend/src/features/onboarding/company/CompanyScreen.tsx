import { useMutation, useQueryClient } from "@tanstack/react-query";
import { ArrowRight, Globe } from "lucide-react";
import { useState, type ComponentProps } from "react";
import { useNavigate } from "react-router";
import { useCan } from "../../../api/auth";
import { ApiError, type Schemas } from "../../../api/client";
import { saveCompany, statusKey, useStatus } from "../../../api/onboarding";
import { Alert } from "../../../components/Alert";
import { Button } from "../../../components/Button";
import { Card } from "../../../components/Card";
import { FormField } from "../../../components/FormField";
import { Select } from "../../../components/Select";
import { TextInput } from "../../../components/TextInput";
import { Tooltip } from "../../../components/Tooltip";
import { FORBIDDEN_MESSAGE, isForbidden } from "../../auth/permissions";
import { browserCountry, countryOptions, currencyForCountry, currencyOptions } from "../../../lib/locale";
import { Page } from "../../../shell/Page";
import { useSession } from "../../../state/session";
import { validateCompany } from "./validation";

const FORM_ID = "company-form";
const READ_ONLY = "Only an admin or business reviewer can change company details.";

export function CompanyScreen() {
  const navigate = useNavigate();
  const queryClient = useQueryClient();
  const setCompanyName = useSession((s) => s.setCompanyName);
  const canEdit = useCan("edit_company");
  const stage = useStatus().data?.stage;

  const [name, setName] = useState("");
  const [website, setWebsite] = useState("");
  const [country, setCountry] = useState<string>(() => browserCountry() ?? "");
  const [currency, setCurrency] = useState<string>(() => currencyForCountry(browserCountry()) ?? "");
  const [currencyTouched, setCurrencyTouched] = useState(false);
  const [submitted, setSubmitted] = useState(false);
  const [serverWebsiteError, setServerWebsiteError] = useState<string | null>(null);

  const save = useMutation({
    mutationFn: saveCompany,
    onSuccess: async (saved) => {
      setCompanyName(saved.name);
      await queryClient.invalidateQueries({ queryKey: statusKey });
      await navigate("/onboarding/connect");
    },
    onError: (error) => {
      if (error instanceof ApiError && error.code === "website_invalid") {
        setServerWebsiteError(error.message);
      }
    },
  });

  const errors = submitted ? validateCompany(name, website) : {};
  const websiteError = errors.website ?? serverWebsiteError;
  const bannerError =
    save.isError && !(save.error instanceof ApiError && save.error.code === "website_invalid");
  const forbidden = save.isError && isForbidden(save.error);

  const body = (): Schemas["SaveCompanyRequest"] => ({
    name: name.trim(),
    website: website.trim(),
    country: country === "" ? null : country,
    currency: currency === "" ? null : currency,
  });

  const onSubmit: ComponentProps<"form">["onSubmit"] = (event) => {
    event.preventDefault();
    setSubmitted(true);
    const found = validateCompany(name, website);
    if (found.name !== undefined || found.website !== undefined) return;
    save.mutate(body());
  };

  return (
    <Page scene="company"
      signal={[name.trim() !== "", website.trim() !== "", country, currency].join(":")}
      title="Set up your analytics"
      subtitle="In about an hour of your time, spread over a day or two, we'll learn your data and your business so you can ask questions in plain language."
      footer={
        <>
          <span />
          {canEdit ? (
            <Button
              type="submit"
              form={FORM_ID}
              loading={save.isPending}
              loadingLabel="Saving…"
              iconAfter={ArrowRight}
            >
              Continue
            </Button>
          ) : stage !== undefined && stage !== "company" ? (
            // Read-only, but this step is done: moving on needs no save.
            <Button
              iconAfter={ArrowRight}
              onClick={() => {
                void navigate("/onboarding/connect");
              }}
            >
              Continue
            </Button>
          ) : (
            <Tooltip content={READ_ONLY}>
              {(id) => (
                <Button iconAfter={ArrowRight} disabled aria-describedby={id}>
                  Continue
                </Button>
              )}
            </Tooltip>
          )}
        </>
      }
    >
      {!canEdit && <Alert tone="info" title={READ_ONLY} />}

      {forbidden && <Alert tone="err" role="alert" title={FORBIDDEN_MESSAGE} />}
      {bannerError && !forbidden && (
        <Alert
          tone="err"
          role="alert"
          title="We couldn't save this. Check your connection and try again."
          actions={
            <Button
              variant="secondary"
              onClick={() => {
                save.mutate(body());
              }}
            >
              Retry
            </Button>
          }
        />
      )}

      <Card>
        <form id={FORM_ID} noValidate onSubmit={onSubmit}>
          <fieldset disabled={save.isPending || !canEdit} className="flex flex-col gap-5">
            <legend className="sr-only">Your company</legend>
            <FormField label="Company name" required error={errors.name}>
              {(control) => (
                <TextInput
                  control={control}
                  value={name}
                  maxLength={100}
                  autoComplete="organization"
                  placeholder="Acme Industries"
                  onChange={(e) => {
                    setName(e.target.value);
                  }}
                />
              )}
            </FormField>
            <FormField
              label="Company website"
              required
              error={websiteError}
              help={
                <span className="inline-flex items-center gap-1">
                  <Globe aria-hidden="true" className="size-3.5" strokeWidth={1.75} />
                  Your main public website, for example acme.com.
                </span>
              }
            >
              {(control) => (
                <TextInput
                  control={control}
                  value={website}
                  inputMode="url"
                  autoComplete="url"
                  placeholder="https://www.example.com"
                  onChange={(e) => {
                    setWebsite(e.target.value);
                    setServerWebsiteError(null);
                  }}
                />
              )}
            </FormField>
            <div className="grid gap-5 sm:grid-cols-2">
              <FormField label="Country" help="Sets how numbers, dates and money are shown.">
                {(control) => (
                  <Select
                    control={control}
                    options={countryOptions()}
                    placeholder="Choose a country"
                    value={country}
                    onChange={(e) => {
                      const next = e.target.value;
                      setCountry(next);
                      const suggested = currencyForCountry(next === "" ? null : next);
                      if (!currencyTouched && suggested !== null) setCurrency(suggested);
                    }}
                  />
                )}
              </FormField>
              <FormField label="Currency" help="Detected from your country; change it if needed.">
                {(control) => (
                  <Select
                    control={control}
                    options={currencyOptions()}
                    placeholder="Choose a currency"
                    value={currency}
                    onChange={(e) => {
                      setCurrency(e.target.value);
                      setCurrencyTouched(true);
                    }}
                  />
                )}
              </FormField>
            </div>
          </fieldset>
        </form>
      </Card>
    </Page>
  );
}
