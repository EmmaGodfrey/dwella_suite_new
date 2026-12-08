import React, { useEffect, useRef, useState } from "react";
import { Button, Field, Input, Select } from "@fluentui/react-components";
import { toast } from "react-toastify";
import { useBulkHistoryFile, useBulkHistoryPreview, useRecordBulkHistory } from "../../Services/bulkPaymentHistory";
import { FormModal } from "../../shared/components/FormFlow";
import { paymentMethods } from "../../shared/billing";
import { formatMoney, toIsoDate } from "../../shared/format";
import { BULK_COLUMNS, bulkApiErrors, bulkHistoryErrors, bulkRequest } from "../../shared/bulkPaymentHistory.mjs";
import "./payments.scss";

export default function RecordBulkHistoryDrawer({ onClose }) {
  const today = toIsoDate(new Date());
  const [rows, setRows] = useState([]);
  const [errors, setErrors] = useState([]);
  const [review, setReview] = useState(null);
  const [operation, setOperation] = useState(() => crypto.randomUUID());
  const fileInput = useRef(null);
  const reviewSection = useRef(null);
  const file = useBulkHistoryFile();
  const preview = useBulkHistoryPreview();
  const record = useRecordBulkHistory();
  const busy = file.isPending || preview.isPending || record.isPending;
  const payload = bulkRequest(rows);
  const signature = JSON.stringify(payload);
  const reviewed = review?.signature === signature;
  const ready = reviewed && review.data.ok;
  useEffect(() => {
    if (reviewed) {
      reviewSection.current?.focus({ preventScroll: true });
      reviewSection.current?.scrollIntoView({ block: "start", behavior: "instant" });
    }
  }, [reviewed, review]);
  const changed = () => { setReview(null); setErrors([]); };
  const edit = (index, field, value) => {
    setRows((all) => all.map((row, i) => i === index ? { ...row, [field]: value, error: undefined } : row));
    changed();
  };
  async function upload(event) {
    const chosen = event.target.files?.[0]; event.target.value = "";
    if (!chosen) return;
    if (!/\.(csv|xlsx)$/i.test(chosen.name) || chosen.size > 1_000_000) {
      setErrors(["Choose a CSV or XLSX file up to 1 MB."]); return;
    }
    try {
      const result = await file.mutateAsync(chosen);
      // Keep this attempt's identity if a previous save lost its response. Replacing
      // the file must not turn an uncertain partial payment into a second operation.
      setRows(result.rows); changed();
    } catch (error) { setErrors(bulkApiErrors(error)); }
  }
  async function submit(event) {
    event.preventDefault();
    if (busy) return;
    const problems = bulkHistoryErrors(rows, today);
    setErrors(problems);
    if (problems.length) return;
    try {
      if (!ready) {
        const data = await preview.mutateAsync(payload);
        setReview({ signature, data }); return;
      }
      const receipts = await record.mutateAsync({ ...payload, review: review.data.review, operation_id: operation });
      toast.success(`${receipts.length} payment${receipts.length === 1 ? "" : "s"} recorded. Receipts are ready.`);
      onClose();
    } catch (error) {
      if (error.status === 409) { setReview(null); setOperation(crypto.randomUUID()); }
      setErrors(bulkApiErrors(error));
    }
  }
  return <FormModal title="Import rent payments" wide busy={busy} onClose={onClose} onSubmit={submit} errors={errors}
    description="Record payments for several tenants and months from one spreadsheet. Review every match before recording. The whole batch saves together; nothing is sent to tenants."
    submitLabel={ready ? `Record ${rows.length} payment${rows.length === 1 ? "" : "s"}` : "Review payments"} pendingLabel="Checking and saving…">
    <div className="dwella-history-tools">
      <input ref={fileInput} type="file" accept=".csv,.xlsx" hidden onChange={upload} />
      <Button onClick={() => fileInput.current?.click()}>Upload CSV or Excel</Button>
      <a download="tenant-rent-payments.csv" href={`data:text/csv;charset=utf-8,${encodeURIComponent(BULK_COLUMNS)}`}>Download CSV template</a>
    </div>
    <p className="dwella-muted-copy">Use NRC or the tenant's phone number. If you enter both, both must match. Property and Unit are optional unless more than one tenancy covers the month. Names appear in Review.</p>
    <p className="dwella-muted-copy">One row per tenant, unit and month, up to 100 rows and 1 MB. Keep NRC and Phone columns as text in Excel. Add Month, Amount, Date paid and Method; Reference and Notes are optional.</p>
    {errors.length ? <div role="alert" className="dwella-alert danger">{errors.map((error, i) => <p key={i}>{error}</p>)}</div> : null}
    {reviewed ? <section ref={reviewSection} tabIndex={-1} className="dwella-month-review" aria-label="Review imported payments">
      {ready ? <>
        <p><strong>{formatMoney(Number(review.data.total))}</strong> across {rows.length} payment{rows.length === 1 ? "" : "s"}. {review.data.new_invoices} new rent invoice{review.data.new_invoices === 1 ? "" : "s"} will be created.</p>
        <p>{rows.length} receipt{rows.length === 1 ? "" : "s"} will be created. Nothing is sent to tenants.</p>
      </> : <p role="alert">Some rows need attention below. No payments have been recorded. Correct them and review again.</p>}
    </section> : null}
    {!rows.length ? <p className="dwella-muted-copy">Download the template, enter the rent you received, then upload it here. Uploading records nothing.</p> :
      <p>{rows.length} payment row{rows.length === 1 ? "" : "s"}. Open a row to correct its details.</p>}
    {rows.map((row, index) => {
      const outcome = reviewed ? review.data.rows[index] : null;
      return <section className="dwella-history-row" key={index} aria-label={`Payment row ${index + 1}`}>
        <div className="dwella-history-row-head">
          <strong>Row {index + 1} · {row.month || "Month missing"} · {formatMoney(Number(row.amount) || 0)}</strong>
          <Button size="small" onClick={() => { setRows((all) => all.filter((_, i) => i !== index)); changed(); }}>Remove row {index + 1}</Button>
        </div>
        {outcome?.ok ? <p className="dwella-bulk-match" role="status"><strong>{outcome.tenant}</strong> · {outcome.property} · {outcome.unit}<br />
          {outcome.invoice || "New rent invoice"} · {row.paid_on} · {paymentMethods.find((m) => m.value === row.method)?.label} · {formatMoney(Number(outcome.balance_after))} left owed</p> : null}
        {outcome?.error || row.error ? <p role="alert">{outcome?.error || row.error}</p> : null}
        <details>
          <summary>Edit row {index + 1}</summary>
          <div className="dwella-history-fields">
            {[
              ["nrc", "NRC", "text", 40], ["phone", "Phone", "text", 40],
              ["property", "Property", "text", 180], ["unit", "Unit", "text", 120],
              ["month", "Month", "month"], ["amount", "Amount (ZMW)", "text"],
              ["paid_on", "Date paid", "date"], ["reference", "Reference", "text", 80], ["notes", "Notes", "text", 2000],
            ].map(([key, label, type, maxLength]) => <Field key={key} label={`${label} · row ${index + 1}`} required={["month", "amount", "paid_on"].includes(key)}>
              <Input type={type} value={row[key] || ""} maxLength={maxLength} max={key === "paid_on" ? today : undefined}
                inputMode={key === "amount" ? "decimal" : undefined} onChange={(_, data) => edit(index, key, data.value)} />
            </Field>)}
            <Field label={`Method · row ${index + 1}`}><Select value={row.method} onChange={(_, data) => edit(index, "method", data.value)}>
              <option value="" disabled>Choose method</option>
              {paymentMethods.map((method) => <option key={method.value} value={method.value}>{method.label}</option>)}
            </Select></Field>
          </div>
        </details>
      </section>;
    })}
  </FormModal>;
}
