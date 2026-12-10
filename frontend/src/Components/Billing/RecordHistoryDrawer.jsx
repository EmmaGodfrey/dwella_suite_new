import React, { useEffect, useRef, useState } from "react";
import { Button, Combobox, Field, Input, Option, Select } from "@fluentui/react-components";
import { toast } from "react-toastify";
import { useTenantsQuery } from "../../Services/queries";
import { useHistoryFile, useHistoryPreview, useRecordHistory } from "../../Services/paymentHistory";
import { FormModal } from "../../shared/components/FormFlow";
import { paymentMethods } from "../../shared/billing";
import { toIsoDate, formatMoney } from "../../shared/format";
import { historyErrors } from "../../shared/paymentHistory.mjs";
import "./payments.scss";

export default function RecordHistoryDrawer({ onClose }) {
  const today = toIsoDate(new Date());
  const blank = () => ({ month: "", amount: "", paid_on: today, method: "cash", reference: "", notes: "" });
  const [tenant, setTenant] = useState("");
  const [name, setName] = useState("");
  const [search, setSearch] = useState("");
  const [debounced, setDebounced] = useState("");
  const [rows, setRows] = useState(() => [blank()]);
  const [errors, setErrors] = useState([]);
  const [review, setReview] = useState(null);
  const [operation] = useState(() => crypto.randomUUID());
  const uploadInput = useRef(null);
  useEffect(() => { const timer = setTimeout(() => setDebounced(search), 250); return () => clearTimeout(timer); }, [search]);
  const tenants = useTenantsQuery({ search: debounced, page_size: 20 });
  const preview = useHistoryPreview();
  const record = useRecordHistory();
  const file = useHistoryFile();
  const busy = preview.isPending || record.isPending || file.isPending;
  const payload = { tenant, rows: rows.map(({ error, ...row }) => row) };
  const signature = JSON.stringify(payload);
  const reviewed = review?.signature === signature;
  const ready = reviewed && review.rows.every((row) => row.ok);
  const failure = (error) => setErrors([error.message || "Could not complete this request. Please try again."]);
  const edit = (index, field, value) => {
    setRows((current) => current.map((row, i) => i === index ? { ...row, [field]: value, error: undefined } : row));
    setReview(null); setErrors([]);
  };
  async function submit(event) {
    event.preventDefault();
    if (busy) return;
    const problems = historyErrors(tenant, rows, today);
    setErrors(problems);
    if (problems.length) return;
    try {
      if (!ready) {
        const result = await preview.mutateAsync(payload);
        setReview({ signature, rows: result.rows, token: result.review });
        return;
      }
      const receipts = await record.mutateAsync({ ...payload, operation_id: operation, review: review.token });
      toast.success(`${receipts.length} month${receipts.length === 1 ? "" : "s"} recorded. Receipts are ready.`);
      onClose();
    } catch (error) { failure(error); }
  }
  async function readFile(event) {
    const chosen = event.target.files?.[0]; event.target.value = "";
    if (!chosen) return;
    if (!/\.(csv|xlsx)$/i.test(chosen.name) || chosen.size > 1000000) { setErrors(["Choose a CSV or XLSX file up to 1 MB."]); return; }
    try {
      const result = await file.mutateAsync(chosen);
      setRows(result.rows); setReview(null); setErrors([]);
    } catch (error) { failure(error); }
  }
  return <FormModal title="Record several months" wide busy={busy} onClose={onClose} onSubmit={submit}
    description="Record rent already received, month by month. Each month must belong to one clear lease. Missing rent invoices are created; nothing is sent to the tenant."
    submitLabel={ready ? "Record months" : "Review months"} pendingLabel="Checking and saving…">
    <Field label="Tenant" required>
      <Combobox freeform placeholder="Search for a tenant" value={search || name} selectedOptions={tenant ? [tenant] : []}
        onChange={(event) => { setSearch(event.target.value); setTenant(""); setName(""); setReview(null); }}
        onOptionSelect={(_, data) => { setTenant(data.optionValue || ""); setName(data.optionText || ""); setSearch(""); setReview(null); }}>
        {(tenants.data?.results || []).map((item) => <Option key={item.id} value={item.id} text={item.full_name}>{item.full_name}</Option>)}
      </Combobox>
    </Field>
    {tenants.isError ? <p role="alert">Could not load tenants. <Button onClick={() => tenants.refetch()}>Retry</Button></p> : null}
    <div className="dwella-history-tools">
      <input ref={uploadInput} type="file" accept=".csv,.xlsx" hidden onChange={readFile} />
      <Button onClick={() => uploadInput.current?.click()}>Upload CSV or Excel</Button>
      <a download="rent-months.csv" href="data:text/csv;charset=utf-8,Month%2CAmount%2CDate%20paid%2CMethod%2CReference%2CNotes%0A">Download CSV template</a>
    </div>
    <p className="dwella-muted-copy">Up to 36 months. Upload columns: Month, Amount, Date paid, Method; Reference and Notes are optional. Review before recording.</p>
    {errors.length ? <div role="alert" className="dwella-alert danger">{errors.map((error, i) => <p key={i}>{error}</p>)}</div> : null}
    {rows.map((row, i) => <section key={i} className="dwella-history-row" aria-label={`Month row ${i + 1}`}>
      <div className="dwella-history-row-head"><strong>Month {i + 1}</strong><Button size="small" disabled={rows.length === 1} onClick={() => { setRows(rows.filter((_, n) => n !== i)); setReview(null); }}>Remove month {i + 1}</Button></div>
      <div className="dwella-history-fields">
        <Field label={`Month ${i + 1}`} required><Input type="month" value={row.month} onChange={(_, d) => edit(i, "month", d.value)} /></Field>
        <Field label={`Amount ${i + 1} (ZMW)`} required><Input inputMode="decimal" value={row.amount} onChange={(_, d) => edit(i, "amount", d.value)} /></Field>
        <Field label={`Date paid ${i + 1}`} required><Input type="date" max={today} value={row.paid_on} onChange={(_, d) => edit(i, "paid_on", d.value)} /></Field>
        <Field label={`Method ${i + 1}`}><Select value={row.method} onChange={(_, d) => edit(i, "method", d.value)}>{paymentMethods.map((method) => <option key={method.value} value={method.value}>{method.label}</option>)}</Select></Field>
        <Field label={`Reference ${i + 1}`}><Input maxLength={80} value={row.reference} onChange={(_, d) => edit(i, "reference", d.value)} /></Field>
        <Field label={`Note ${i + 1}`}><Input maxLength={2000} value={row.notes} onChange={(_, d) => edit(i, "notes", d.value)} /></Field>
      </div>
      {row.error ? <p role="alert">{row.error}</p> : null}
      {reviewed ? <p role={review.rows[i]?.error ? "alert" : "status"}>{review.rows[i]?.error || `${review.rows[i]?.lease} · ${review.rows[i]?.invoice || "New monthly invoice"} · ${formatMoney(Number(row.amount))} received of ${formatMoney(review.rows[i]?.balance)} owed`}</p> : null}
    </section>)}
    <Button disabled={rows.length >= 36} onClick={() => { setRows([...rows, blank()]); setReview(null); }}>Add month</Button>
  </FormModal>;
}
