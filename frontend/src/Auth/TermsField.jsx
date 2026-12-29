import React from "react";
import { Checkbox, Field } from "@fluentui/react-components";
import { termsAccepted } from "../shared/terms";

const SITE = "https://dwella.properties";

/** Accepting the Dwella terms. `accepted` holds the version that was ticked. */
export default function TermsField({ version, accepted, onChange, fieldProps }) {
  return (
    <Field {...fieldProps}>
      <Checkbox
        checked={termsAccepted(accepted, version)}
        onChange={(_, data) => onChange(data.checked === true && version ? version : "")}
        label={
          <>
            I accept the{" "}
            <a href={`${SITE}/product-terms`} target="_blank" rel="noreferrer">Dwella terms</a>{" "}
            and have read the{" "}
            <a href={`${SITE}/privacy`} target="_blank" rel="noreferrer">privacy policy</a>.
          </>
        }
      />
    </Field>
  );
}
