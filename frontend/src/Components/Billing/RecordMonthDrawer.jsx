import React, { useEffect, useMemo, useRef, useState } from "react";
import { Button, Checkbox, Combobox, Field, Input, Option, Select, Spinner } from "@fluentui/react-components";
import { toast } from "react-toastify";
import { usePropertiesQuery } from "../../Services/queries";
import { useMonthPreview, useMonthSheet, useRecordMonth } from "../../Services/monthChecklist";
import { FormModal } from "../../shared/components/FormFlow";
import { paymentMethods } from "../../shared/billing";
import { formatMoney, toIsoDate } from "../../shared/format";
import {
  STATUS_LABELS, amountFor, checklistErrors, choicesFor, coverText, defaultChoice,
  isCurrentMonth, maxMonth, rebindPicks, requestBody,
} from "../../shared/monthChecklist.mjs";
import "./payments.scss";

const monthLabel = (month) => new Date(`${month}-01T00:00:00`).toLocaleString("en-GB", { month: "long", year: "numeric" });

export default function RecordMonthDrawer({ onClose }) {
  const today = toIsoDate(new Date());
  const [property, setProperty] = useState("");
  const [propertyName, setPropertyName] = useState("");
  const [search, setSearch] = useState("");
  const [debounced, setDebounced] = useState("");
  const [month, setMonth] = useState(today.slice(0, 7));
  const [method, setMethod] = useState("cash");
  const [sendReceipts, setSendReceipts] = useState(true);
  const [picks, setPicks] = useState({});
  const [errors, setErrors] = useState([]);
  const [review, setReview] = useState(null);
  const reviewSection = useRef(null);
  const [operation, setOperation] = useState(() => crypto.randomUUID());
  useEffect(() => { const t = setTimeout(() => setDebounced(search), 250); return () => clearTimeout(t); }, [search]);
  const properties = usePropertiesQuery({ search: debounced, page_size: 20 });
  const sheet = useMonthSheet(property, month);
  const preview = useMonthPreview();
  const record = useRecordMonth();
  const busy = preview.isPending || record.isPending;
  const current = isCurrentMonth(month, today);
  const rows = useMemo(() => sheet.data?.rows || [], [sheet.data]);
  const labels = useMemo(() => Object.fromEntries(rows.map((r) => [r.row, `${r.unit} · ${r.tenant}`])), [rows]);
  // A refreshed sheet can give a tenancy a new row id (its invoice was just created
  // elsewhere). Keep what was entered by moving it to the row of the same lease.
  useEffect(() => {
    if (sheet.isSuccess) setPicks((all) => rebindPicks(all, rows));
  }, [rows, sheet.isSuccess]);
  const payload = requestBody({ property, month, picks, sendReceipts: current && sendReceipts });
  const signature = JSON.stringify(payload);
  const reviewed = review?.signature === signature;
  const ready = reviewed && review.data.ok;
  useEffect(() => {
    if (ready) {
      reviewSection.current?.focus({ preventScroll: true });
      reviewSection.current?.scrollIntoView({ block: "start", behavior: "instant" });
    }
  }, [ready, review]);

  // A new property or month is a new sheet: nothing ticked, nothing reviewed.
  const reset = () => { setPicks({}); setReview(null); setErrors([]); };
  const changed = () => { setReview(null); setErrors([]); };
  const tick = (row, on) => {
    setPicks((all) => {
      const next = { ...all };
      if (!on) delete next[row.row];
      else {
        const choice = defaultChoice(row);
        next[row.row] = { choice, amount: amountFor(row, choice), paid_on: today, method, reference: "", label: labels[row.row], lease: row.lease };
      }
      return next;
    });
    changed();
  };
  const edit = (row, patch) => {
    setPicks((all) => ({ ...all, [row.row]: { ...all[row.row], ...patch } }));
    changed();
  };
  const tickAllUnpaid = () => {
    rows.filter((r) => ["not_paid", "part_paid", "not_billed"].includes(r.status) && !picks[r.row]).forEach((r) => tick(r, true));
  };
  const setMethodForAll = (value) => {
    setMethod(value);
    setPicks((all) => Object.fromEntries(Object.entries(all).map(([k, p]) => [k, { ...p, method: value }])));
    changed();
  };

  async function submit(event) {
    event.preventDefault();
    if (busy) return;
    const problems = checklistErrors({ property, month, picks, today });
    setErrors(problems);
    if (problems.length) return;
    try {
      if (!ready) {
        const data = await preview.mutateAsync(payload);
        setReview({ signature, data });
        // The sheet may be out of date (another payment, a new invoice): refresh it so
        // the rows and suggested amounts match what the server just checked.
        if (!data.ok) { setErrors(data.errors); sheet.refetch(); }
        return;
      }
      const receipts = await record.mutateAsync({ ...payload, review: review.data.review, operation_id: operation });
      toast.success(`${receipts.length} receipt${receipts.length === 1 ? "" : "s"} created for ${count} tenant${count === 1 ? "" : "s"}.`);
      onClose();
    } catch (error) {
      if (error.status === 409) {
        // The sheet moved under us: show the fresh state and ask for a new review.
        setReview(null);
        setOperation(crypto.randomUUID());
        sheet.refetch();
        setErrors([error.message || "Something changed since you reviewed. Review again."]);
        return;
      }
      const detail = error.data && typeof error.data === "object" ? Object.values(error.data).flat().map(String) : [];
      setErrors(detail.length ? detail : [error.message || "Could not complete this request. Please try again."]);
    }
  }

  const count = Object.keys(picks).length;
  const total = Object.values(picks).reduce((sum, p) => sum + (Number(p.amount) || 0), 0);
  const result = reviewed ? Object.fromEntries(review.data.rows.map((r) => [r.row, r])) : {};

  return <FormModal title="Record a month" wide busy={busy} onClose={onClose} onSubmit={submit} errors={errors}
    description="Tick everyone in a property who paid for the month. A payment can also cover months ahead. Review before recording."
    submitLabel={ready ? `Record payments for ${count} tenant${count === 1 ? "" : "s"}` : "Review"} pendingLabel="Checking and saving…">
    <div className="dwella-month-controls">
      <Field label="Property" required>
        <Combobox freeform placeholder="Search for a property" value={search || propertyName} selectedOptions={property ? [property] : []}
          onChange={(event) => { setSearch(event.target.value); setProperty(""); setPropertyName(""); reset(); }}
          onOptionSelect={(_, data) => { setProperty(data.optionValue || ""); setPropertyName(data.optionText || ""); setSearch(""); reset(); }}>
          {(properties.data?.results || []).map((item) => <Option key={item.id} value={item.id} text={item.name}>{item.name}</Option>)}
        </Combobox>
      </Field>
      <Field label="Month" required>
        <Input type="month" max={maxMonth(today)} value={month} onChange={(_, d) => { setMonth(d.value); reset(); }} />
      </Field>
      <Field label="Method for everyone">
        <Select value={method} onChange={(_, d) => setMethodForAll(d.value)}>
          {paymentMethods.map((m) => <option key={m.value} value={m.value}>{m.label}</option>)}
        </Select>
      </Field>
    </div>

    {errors.length ? <div role="alert" className="dwella-alert danger">{errors.map((e, i) => <p key={i}>{e}</p>)}</div> : null}

    {!property ? <p className="dwella-muted-copy">Choose a property to see its tenants for {monthLabel(month)}.</p>
      : sheet.isLoading ? <div className="dwella-muted-copy"><Spinner size="tiny" label="Loading tenants…" labelPosition="after" /></div>
      : sheet.isError ? <p role="alert">Could not load this property's tenants. <Button size="small" onClick={() => sheet.refetch()}>Retry</Button></p>
      : !rows.length ? <p className="dwella-muted-copy">No lease in this property covers {monthLabel(month)}. Only months inside a lease can be recorded.</p>
      : <>
        <div className="dwella-month-toolbar">
          <span>{rows.length} tenanc{rows.length === 1 ? "y" : "ies"} · {count} ticked{count ? ` · ${formatMoney(total)}` : ""}</span>
          <Button size="small" onClick={tickAllUnpaid}>Tick all unpaid</Button>
        </div>
        <ul className="dwella-month-rows">
          {rows.map((row) => {
            const pick = picks[row.row];
            const choices = choicesFor(row);
            const outcome = result[row.row];
            const name = labels[row.row];
            return <li key={row.row} data-ticked={pick ? "true" : undefined}>
              <div className="dwella-month-row-head">
                <Checkbox checked={Boolean(pick)} disabled={!choices.length} onChange={(_, d) => tick(row, d.checked)}
                  label={<span><strong>{row.unit}</strong> · {row.tenant}</span>} />
                <span className="dwella-month-status" data-status={row.status}>{STATUS_LABELS[row.status]}</span>
                <span className="dwella-month-owed">{Number(row.owed) > 0 ? `${formatMoney(Number(row.owed))} owed` : "Nothing owed"}</span>
              </div>
              {pick ? <div className="dwella-month-fields" role="group" aria-label={`Payment from ${name}`}>
                <Field label="Paid for">
                  <Select value={pick.choice} onChange={(_, d) => edit(row, { choice: d.value, ...(d.value === "custom" ? {} : { amount: amountFor(row, d.value) }) })}>
                    {choices.map((c) => <option key={c.value} value={c.value}>{c.label}</option>)}
                  </Select>
                </Field>
                <Field label="Amount (ZMW)" required>
                  <Input inputMode="decimal" value={pick.amount} onChange={(_, d) => edit(row, { amount: d.value, choice: "custom" })} />
                </Field>
                <Field label="Date paid" required>
                  <Input type="date" max={today} value={pick.paid_on} onChange={(_, d) => edit(row, { paid_on: d.value })} />
                </Field>
                <Field label="Method">
                  <Select value={pick.method} onChange={(_, d) => edit(row, { method: d.value })}>
                    {paymentMethods.map((m) => <option key={m.value} value={m.value}>{m.label}</option>)}
                  </Select>
                </Field>
                <Field label="Reference" className="dwella-month-reference">
                  <Input maxLength={80} value={pick.reference} onChange={(_, d) => edit(row, { reference: d.value })} />
                </Field>
              </div> : null}
              {pick && outcome ? <p role="status" className="dwella-month-cover">
                Covers {coverText(outcome.allocations)}
                {outcome.allocations.some((a) => a.new_invoice) ? " · a new invoice will be created" : ""}
              </p> : null}
            </li>;
          })}
        </ul>
        {current ? <Checkbox checked={sendReceipts} onChange={(_, d) => { setSendReceipts(Boolean(d.checked)); changed(); }}
          label="Send receipts to tenants (email, and WhatsApp or SMS where they turned it on)" />
          : <p className="dwella-muted-copy">{month > today.slice(0, 7) ? "Receipts are only sent for the current month." : "Past months send nothing to tenants."}</p>}
      </>}

    {reviewed && review.data.ok ? <section ref={reviewSection} tabIndex={-1} className="dwella-month-review" aria-label="Review">
      <p><strong>{formatMoney(Number(review.data.total))}</strong> from {review.data.rows.length} tenant{review.data.rows.length === 1 ? "" : "s"}, {review.data.receipts} receipt{review.data.receipts === 1 ? "" : "s"}.</p>
      <p>{review.data.receipts_to_send ? `This sends ${review.data.receipts_to_send} receipt${review.data.receipts_to_send === 1 ? "" : "s"} to tenants.` : "Nothing is sent to tenants."}</p>
      {review.data.new_invoices.length ? <>
        <p>New rent invoices will be created for:</p>
        <ul>{review.data.new_invoices.map((n, i) => <li key={i}>{n.tenancy} · {monthLabel(n.month.slice(0, 7))} · {formatMoney(Number(n.total ?? n.rent))} including monthly extras</li>)}</ul>
      </> : <p>No new invoices are needed.</p>}
    </section> : null}
  </FormModal>;
}
