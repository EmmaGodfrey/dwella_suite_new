import React from "react";
import { Button, Field, Input, Select } from "@fluentui/react-components";

export default function MonthlyChargeFields({ rows, onChange, disabled = false }) {
  const change = (i, key, value) => onChange(rows.map((row, n) => n === i ? { ...row, [key]: value } : row));
  return <div className="dwella-monthly-charge-fields">
    {rows.map((row, i) => <div className="dwella-form-grid" key={i}>
      <Field label={`Charge ${i + 1}`} required><Input maxLength={120} value={row.name} disabled={disabled} placeholder="e.g. Water" onChange={(_, d) => change(i, "name", d.value)} /></Field>
      <Field label={`Amount ${i + 1} (ZMW)`} required><Input type="number" min="0.01" step="0.01" value={String(row.amount)} disabled={disabled} onChange={(_, d) => change(i, "amount", d.value)} /></Field>
      <Field label={`Type ${i + 1}`}><Select value={row.kind} disabled={disabled} onChange={(_, d) => change(i, "kind", d.value)}><option value="utility">Utility</option><option value="other">Other monthly charge</option></Select></Field>
      <Button disabled={disabled} onClick={() => onChange(rows.filter((_, n) => n !== i))}>Remove charge {i + 1}</Button>
    </div>)}
    <Button disabled={disabled || rows.length >= 20} onClick={() => onChange([...rows, { name: "", amount: "", kind: "utility" }])}>Add monthly charge</Button>
  </div>;
}
