import React, { useEffect, useState } from "react";
import { Checkbox, Combobox, Dropdown, Field, Input, Option, Textarea } from "@fluentui/react-components";
import { toast } from "react-toastify";

import { usePaymentPlanQuery, useTenantsQuery } from "../../Services/queries";
import { useRecordTenantPaymentMutation } from "../../Services/mutations";
import { paymentMethodLabel, paymentMethods } from "../../shared/billing";
import { formatDate, formatMoney, toIsoDate } from "../../shared/format";
import { useFormErrors } from "../../shared/useFormErrors";
import { FormModal } from "../../shared/components/FormFlow";

const FIELDS = ["tenant", "amount", "method", "paid_on", "reference", "notes", "operation_id"];

// Names this one attempt, so sending it again (a lost reply, a double click) is never paid twice.
const newOperationId = () =>
  globalThis.crypto?.randomUUID
    ? globalThis.crypto.randomUUID()
    : "xxxxxxxx-xxxx-4xxx-yxxx-xxxxxxxxxxxx".replace(/[xy]/g, (char) => {
        const digit = Math.floor(Math.random() * 16);
        return (char === "x" ? digit : (digit & 3) | 8).toString(16);
      });

const useDebounced = (value, delay = 250) => {
  const [settled, setSettled] = useState(value);
  useEffect(() => {
    const timer = setTimeout(() => setSettled(value), delay);
    return () => clearTimeout(timer);
  }, [value, delay]);
  return settled;
};

// Money that reached the landlord outside Dwella, for a tenant rather than one invoice.
// It fills the oldest open invoice first and carries on to the next; one receipt per invoice.
export default function RecordTenantPaymentDrawer({ onClose, onSaved }) {
  const [tenantId, setTenantId] = useState("");
  const [tenantName, setTenantName] = useState("");
  const [tenantSearch, setTenantSearch] = useState("");
  const [advance, setAdvance] = useState(false);
  const [operationId] = useState(newOperationId);
  const [form, setForm] = useState({ amount: "", method: "mobile_money", paid_on: toIsoDate(new Date()), reference: "", notes: "" });
  const { errors, validate, clearError, fieldProps, showServerErrors } = useFormErrors();
  const search = useDebounced(tenantSearch.trim());
  const tenantsQuery = useTenantsQuery({ page_size: 20, ordering: "full_name", ...(search ? { search } : {}) }, { staleTime: 30_000 });
  const tenants = tenantsQuery.data?.results || [];
  const amountText = String(form.amount).replace(/,/g, "").trim();
  const validAmount = /^\d+(\.\d{1,2})?$/.test(amountText) && Number(amountText) > 0;
  const amount = validAmount ? Number(amountText) : 0;
  const planQuery = usePaymentPlanQuery(tenantId, useDebounced(validAmount ? Number(amountText).toFixed(2) : "0"));
  const serverPlan = planQuery.data;
  const plan = validAmount && serverPlan ? {
    owed: Number(serverPlan.owed), surplus: Number(serverPlan.surplus), rows: serverPlan.rows,
  } : null;
  const held = serverPlan?.held || 0;
  const mutation = useRecordTenantPaymentMutation({
    onSuccess: (payments) => {
      toast.success(payments.length === 1 ? `Payment recorded · ${payments[0].receipt_number}` : `Payment recorded · ${payments.length} receipts`);
      onSaved?.(payments);
    },
    onError: (error) => {
      if (!showServerErrors(error.data, FIELDS)) toast.error(error.message || "Could not record the payment.");
    },
  });
  const update = (key, value) => { setForm((current) => ({ ...current, [key]: value })); clearError(key); };

  const submit = (event) => {
    event.preventDefault();
    if (mutation.isPending) return;
    if (planQuery.isFetching || planQuery.isPlaceholderData || !serverPlan) { toast.info("Wait for the payment breakdown to finish loading."); return; }
    const ok = validate({
      tenant: () => (tenantId ? "" : "Choose a tenant."),
      amount: () => (!validAmount ? "Enter the amount received." : plan?.surplus > 0 && !advance
        ? `${formatMoney(plan.owed)} is owed. Tick the box below to bill the coming months for the rest.` : ""),
      paid_on: () => (!form.paid_on ? "Choose the date it was paid." : form.paid_on > toIsoDate(new Date()) ? "Payment date cannot be in the future." : ""),
    }, event.currentTarget);
    if (!ok) return;
    if (advance && serverPlan?.advance_error) { toast.error(serverPlan.advance_error); return; }
    mutation.mutate({ tenant: tenantId, operation_id: operationId, ...form, amount: amount.toFixed(2), reference: form.reference.trim(), notes: form.notes.trim(), advance: Boolean(plan?.surplus > 0 && advance), ...(advance ? { advance_review: serverPlan?.advance_review } : {}) });
  };

  return (
    <FormModal title="Record payment" wide onClose={onClose} onSubmit={submit} busy={mutation.isPending}
      errors={errors} submitLabel="Record payment" pendingLabel="Recording…"
      description="Money received outside Dwella. It goes to the oldest unpaid invoice first, with a receipt for each invoice it pays.">
      <div className="dwella-form-grid">
        <Field label="Tenant" required hint="Type a name or phone number to search." {...fieldProps("tenant")}>
          <Combobox
            placeholder={tenantsQuery.isLoading ? "Loading tenants…" : "Search for a tenant"}
            freeform
            value={tenantSearch || tenantName}
            selectedOptions={tenantId ? [tenantId] : []}
            onChange={(event) => { setTenantSearch(event.target.value); if (tenantId) { setTenantId(""); setTenantName(""); setAdvance(false); } }}
            onOptionSelect={(_, data) => {
              setTenantId(data.optionValue || "");
              setTenantName(data.optionText || "");
              setTenantSearch("");
              setAdvance(false);
              clearError("tenant");
            }}>
            {tenants.map((item) => <Option key={item.id} value={item.id} text={item.full_name}>{item.full_name}{item.phone_number ? ` · ${item.phone_number}` : ""}</Option>)}
            {!tenants.length && !tenantsQuery.isLoading ? <Option key="none" value="" disabled text="">No tenant found</Option> : null}
          </Combobox>
        </Field>
        <Field label="Amount received (ZMW)" required {...fieldProps("amount")}>
          <Input inputMode="decimal" value={form.amount} onChange={(_, d) => update("amount", d.value)} />
        </Field>
        <Field label="Paid by" required>
          <Dropdown selectedOptions={[form.method]} value={paymentMethodLabel(form.method)} onOptionSelect={(_, d) => update("method", d.optionValue)}>
            {paymentMethods.map((method) => <Option key={method.value} value={method.value}>{method.label}</Option>)}
          </Dropdown>
        </Field>
        <Field label="Date received" required hint="Use an earlier date to catch up on a payment that was made before." {...fieldProps("paid_on")}>
          <Input type="date" value={form.paid_on} max={toIsoDate(new Date())} onChange={(_, d) => update("paid_on", d.value)} />
        </Field>
        <Field label="Reference" hint="Transaction ID, bank reference or cheque number. Shown on each receipt." {...fieldProps("reference")}>
          <Input maxLength={80} value={form.reference} onChange={(_, d) => update("reference", d.value)} />
        </Field>
        <Field label="Note" {...fieldProps("notes")} className="dwella-field-wide">
          <Textarea rows={2} value={form.notes} onChange={(_, d) => update("notes", d.value)} />
        </Field>
      </div>
      {tenantId ? (
        <section className="dwella-record-plan" aria-live="polite" aria-label="Where this payment goes">
          <h3>Where this payment goes</h3>
          {planQuery.isLoading ? <p role="status">Loading open invoices…</p>
            : planQuery.isError ? <p role="alert">Could not load this tenant's invoices.</p>
            : serverPlan && Number(serverPlan.owed) === 0 ? <p>{tenantName} has no unpaid invoices{held ? " that can take a payment" : ""}.</p>
            : !plan ? <p>{formatMoney(Number(serverPlan.owed))} owed. Enter an amount to see how it is applied.</p>
            : (
              <table className="dwella-table">
                <caption className="dwella-visually-hidden">How the payment is applied</caption>
                <thead><tr><th scope="col">Invoice</th><th scope="col">Period</th><th scope="col">Applied</th><th scope="col">Left owing</th></tr></thead>
                <tbody>
                  {plan.rows.map((row) => (
                    <tr key={row.id}><td>{row.reference}</td><td>{row.period_start ? formatDate(row.period_start) : "-"}</td><td>{formatMoney(Number(row.applied))}</td><td>{formatMoney(Number(row.balance_after))}</td></tr>
                  ))}
                </tbody>
              </table>
            )}
          {plan?.surplus > 0 ? (
            <Checkbox checked={advance} onChange={(_, d) => { setAdvance(Boolean(d.checked)); clearError("amount"); }}
              label={`${formatMoney(plan.surplus)} is more than is owed. Bill the lease's coming months and apply it there.`} />
          ) : null}
          {held ? <p className="dwella-drawer-note">{held === 1 ? "1 invoice is" : `${held} invoices are`} waiting on an online payment and left out until it settles.</p> : null}
          {plan?.surplus > 0 && advance ? <>
            <p className="dwella-drawer-note">Each month includes rent and its fixed monthly extras. Deposits and unknown metered amounts are separate. A partial month leaves an unpaid balance.</p>
            {serverPlan?.advance_error ? <p role="alert">{serverPlan.advance_error}</p> : <ul>{serverPlan?.advance_rows?.map((row) => <li key={row.month}><strong>{row.month.slice(0, 7)} · {formatMoney(row.applied)} applied of {formatMoney(row.total)}</strong><p>{row.lines.map((line) => `${line.description}: ${formatMoney(line.amount)}`).join(" · ")}. Balance: {formatMoney(row.balance_after)}</p></li>)}</ul>}
          </> : null}
        </section>
      ) : null}
    </FormModal>
  );
}
