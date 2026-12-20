import React, { useEffect, useState } from "react";
import { Button, Combobox, Field, Input, Option, Radio, RadioGroup } from "@fluentui/react-components";

import { useUnitsQuery } from "../../Services/queries";
import { formatMoney } from "../../shared/format";
import MonthlyChargeFields from "../../shared/components/MonthlyChargeFields";
import { extrasStart } from "../../shared/rentalInventory.mjs";

const unitLabel = (unit) => (unit ? `${unit.name} · ${unit.property_name}` : "");

// Lease terms shared by "Add tenant" and "New lease". `prefix` namespaces the
// field names so a nested form can report `lease.unit` errors on the right field.
export default function LeaseFields({ lease, onChange, fieldProps, prefix = "", section = "all" }) {
  const [search, setSearch] = useState("");
  const [debounced, setDebounced] = useState("");
  useEffect(() => { const timer = setTimeout(() => setDebounced(search), 250); return () => clearTimeout(timer); }, [search]);
  const unitsQuery = useUnitsQuery({ available: "true", search: debounced, page_size: 50, ordering: "name" }, { staleTime: 30_000 });
  const units = unitsQuery.data?.results || [];
  const selected = units.find((unit) => unit.id === lease.unit);
  const extras = extrasStart(lease);
  const props = (name) => fieldProps(`${prefix}${name}`);

  const chooseUnit = (unitId) => {
    const unit = units.find((item) => item.id === unitId);
    setSearch("");
    onChange("unit", unitId);
    onChange("_unitLabel", unitLabel(unit));
    onChange("_rentalSettings", unit?.rental_settings);
    onChange("monthly_charges", (unit?.monthly_charge_defaults || []).map((row) => ({ ...row })));
    // Rent follows the unit until the landlord types their own figure.
    if (unit && (!lease.monthly_rent || lease.monthly_rent === lease._unitRent)) {
      onChange("monthly_rent", String(Number(unit.rent_amount)));
      onChange("_unitRent", String(Number(unit.rent_amount)));
    }
  };

  return (
    <div className="dwella-form-grid">
      {section !== "terms" && <Field
        label="Unit"
        required
        {...props("unit")}
        hint={!unitsQuery.isLoading && !unitsQuery.isError && !units.length ? "No vacant units. Mark a unit vacant or add one under Properties." : undefined}
        className={`dwella-field-wide ${props("unit").className || ""}`}
      >
        <Combobox
          placeholder="Search for a vacant unit"
          selectedOptions={lease.unit ? [lease.unit] : []}
          value={search || (lease.unit ? unitLabel(selected) || lease._unitLabel : "")}
          onChange={(event) => { setSearch(event.target.value); onChange("unit", ""); }}
          onOptionSelect={(_, data) => chooseUnit(data.optionValue)}
        >
          {units.map((unit) => (
            <Option key={unit.id} value={unit.id} text={unitLabel(unit)}>
              <span className="dwella-option-split">
                <span>{unitLabel(unit)}</span>
                <small>{formatMoney(unit.rent_amount, { whole: true })}</small>
              </span>
            </Option>
          ))}
        </Combobox>
        {unitsQuery.isFetching ? <small role="status">Loading units…</small> : unitsQuery.data?.pagination?.next ? <small>Search by unit or property name to narrow the results.</small> : null}
      </Field>}
      {section !== "terms" && unitsQuery.isError && <p role="alert" className="dwella-field-wide">
        Could not load available units. <Button type="button" onClick={() => unitsQuery.refetch()}>Retry units</Button>
      </p>}
      {section !== "unit" && <>
        <Field label="Move-in date" required {...props("start_date")}>
          <Input type="date" value={lease.start_date} onChange={(_, data) => onChange("start_date", data.value)} />
        </Field>
        <Field label="Lease ends" required {...props("end_date")}>
          <Input type="date" value={lease.end_date} min={lease.start_date || undefined} onChange={(_, data) => onChange("end_date", data.value)} />
        </Field>
        <Field label="Monthly rent (ZMW)" required {...props("monthly_rent")}>
          <Input inputMode="decimal" value={lease.monthly_rent} placeholder="3900.00" onChange={(_, data) => onChange("monthly_rent", data.value)} />
        </Field>
        <Field label="Deposit (ZMW)" {...props("deposit_amount")}>
          <Input inputMode="decimal" value={lease.deposit_amount} placeholder="0.00" onChange={(_, data) => onChange("deposit_amount", data.value)} />
        </Field>
        <Field label="Monthly extra charges" className="dwella-field-wide" {...props("monthly_charges")}>
          <p className="dwella-muted-copy">Fixed charges are added to each rent invoice. The security deposit is tracked separately.</p>
          <MonthlyChargeFields rows={lease.monthly_charges || []} onChange={(rows) => onChange("monthly_charges", rows)} />
          <p className="dwella-muted-copy">Monthly total: {formatMoney(Number(lease.monthly_rent || 0) + (lease.monthly_charges || []).reduce((total, row) => total + Number(row.amount || 0), 0))}</p>
        </Field>
        {extras.running && lease.monthly_charges?.length ? <Field label="Charge extras from" required {...props("monthly_charges_from")} hint="This lease has already started. Earlier months are billed for rent only, so old payments you record do not show extras as owed.">
          <Input type="month" min={extras.min} max={extras.max} value={extras.month} onChange={(_, data) => onChange("monthly_charges_from", data.value)} />
        </Field> : null}
        <Field label="Rent due on day" required {...props("rent_due_day")} hint="1–28, so the day exists in every month.">
          <Input type="number" min={1} max={28} value={lease.rent_due_day} onChange={(_, data) => onChange("rent_due_day", data.value)} />
        </Field>
        {section !== "terms" && <LeaseStatus lease={lease} onChange={onChange} />}
      </>}
    </div>
  );
}

export function LeaseStatus({ lease, onChange }) {
  return (
    <Field label="Lease status" className="dwella-field-wide">
      <RadioGroup
        layout="horizontal"
        value={lease.activate ? "active" : "draft"}
        onChange={(_, data) => onChange("activate", data.value === "active")}
      >
        <Radio value="active" label="Start now — tenant moves in" />
        <Radio value="draft" label="Save as draft — sign later" />
      </RadioGroup>
    </Field>
  );
}
