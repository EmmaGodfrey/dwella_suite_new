import React from "react";
import { Field, Select, Switch } from "@fluentui/react-components";
import { rentalPresets } from "../rentalInventory.mjs";

export default function RentalProfileFields({
  value, onChange, presets = {}, defaults = {}, inherit = false,
  disabled = false, showUse = true, showRequirements = true,
  propertyType, useFieldProps = {}, className = "dwella-form-grid",
}) {
  const preset = value.preset || (inherit ? "" : defaults.preset || "");
  const effective = { ...(preset ? presets[preset] : defaults), ...value };
  const incompatible = (key) => propertyType === "land" && ["student", "boarding"].includes(key);
  const defaultLabel = rentalPresets.find(([key]) => key === defaults.preset)?.[1] || "Residential";
  return <div className={className}>
    {showUse && <Field label={inherit ? "Property use" : "Default property use"} {...useFieldProps}>
      <Select value={preset} disabled={disabled} onChange={(_, d) => onChange(d.value ? { preset: d.value } : {})}>
        {inherit ? <option value="" disabled={incompatible(defaults.preset)}>Workspace default: {defaultLabel}</option> : <option value="" disabled>Choose a use</option>}
        {rentalPresets.map(([key, label]) => <option key={key} value={key} disabled={incompatible(key)}>{label}</option>)}
      </Select>
      {inherit && <p className="dwella-muted-copy">How this property is rented. Choose a use here to override the workspace default.{propertyType === "land" ? " Land cannot be student accommodation or a boarding house." : ""}</p>}
    </Field>}
    {showRequirements && <div className="dwella-field-wide dwella-rental-requirements">
      <Switch label="Require a personal billing address" checked={Boolean(effective.billing_address_required)} disabled={disabled} onChange={(_, d) => onChange({ ...value, billing_address_required: d.checked })} />
      <p className="dwella-muted-copy">When optional, documents use the property's address and unit if the tenant has no personal billing address.</p>
      <Switch label="Show optional sponsor contact details" checked={Boolean(effective.sponsor_details_enabled)} disabled={disabled} onChange={(_, d) => onChange({ ...value, sponsor_details_enabled: d.checked })} />
      <Switch label="Show optional institution and student number" checked={Boolean(effective.student_details_enabled)} disabled={disabled} onChange={(_, d) => onChange({ ...value, student_details_enabled: d.checked })} />
    </div>}
  </div>;
}
