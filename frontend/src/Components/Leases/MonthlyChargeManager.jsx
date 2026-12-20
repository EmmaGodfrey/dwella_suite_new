import React, { useState } from "react";
import { Button, Field, Input, Select } from "@fluentui/react-components";
import { toast } from "react-toastify";
import { useDeleteMonthlyCharge, useMonthlyCharges, useSaveMonthlyCharge } from "../../Services/rentals";
import { FormDrawer } from "../../shared/components/FormFlow";
import ConfirmRemove from "../../shared/components/ConfirmRemove";
import { useFormErrors } from "../../shared/useFormErrors";
import { formatMoney } from "../../shared/format";

const monthNow = () => { const now = new Date(); return `${now.getFullYear()}-${String(now.getMonth() + 1).padStart(2, "0")}`; };
export default function MonthlyChargeManager({ lease, canManage }) {
  const [editing, setEditing] = useState(null);
  const [page, setPage] = useState(1);
  const remove = useDeleteMonthlyCharge();
  const query = useMonthlyCharges(lease.id, page, { activeOn: lease.status === "draft" ? `${lease.start_date.slice(0, 7)}-01` : undefined });
  const charges = query.data?.results || [];
  const current = query.data?.current || [];
  return <section className="dwella-surface" aria-label="Monthly extra charges">
    <div className="dwella-detail-actions"><h3>Monthly extra charges</h3>{canManage && ["draft", "active"].includes(lease.status) ? <Button onClick={() => setEditing({})}>Add monthly charge</Button> : null}</div>
    <p className="dwella-muted-copy">Separate lines on each monthly invoice. Security deposits stay separate.</p>
    {query.isPending ? <p role="status">Loading charges…</p> : query.isError ? <p role="alert">Could not load monthly charges. <Button onClick={() => query.refetch()}>Retry</Button></p> : <>
      {!charges.length ? <p>No monthly extra charges.</p> : <div className="dwella-table-wrap"><table className="dwella-table"><thead><tr><th>Charge</th><th>Amount / month</th><th>From</th><th>Through</th><th><span className="dwella-visually-hidden">Actions</span></th></tr></thead><tbody>{charges.map((charge) => <tr key={charge.id}><td>{charge.name}</td><td>{formatMoney(charge.amount)}</td><td>{charge.start_month.slice(0, 7)}</td><td>{charge.end_month?.slice(0, 7) || "Lease end"}</td><td>{canManage && ["draft", "active"].includes(lease.status) ? <div className="dwella-inline-actions"><Button size="small" onClick={() => setEditing(charge)}>Change or end</Button>{charge.can_remove ? <ConfirmRemove name={charge.name} id={charge.id} mutation={remove} success="Monthly charge removed." onRemoved={() => setPage(1)} /> : null}</div> : null}</td></tr>)}</tbody></table></div>}
      {lease.status !== "ended" ? <p><strong>{lease.status === "draft" ? "At lease start" : "This month"}: {formatMoney(Number(lease.monthly_rent) + current.reduce((total, charge) => total + Number(charge.amount), 0))}</strong> including {formatMoney(lease.monthly_rent)} rent.</p> : null}
      {query.data?.pagination?.total_pages > 1 ? <div className="dwella-inline-actions"><Button disabled={page <= 1} onClick={() => setPage(page - 1)}>Previous charges</Button><span>Page {page}</span><Button disabled={!query.data.pagination.next} onClick={() => setPage(page + 1)}>Next charges</Button></div> : null}
    </>}
    {editing ? <ChargeDrawer key={editing.id || "new"} lease={lease} charge={editing} onClose={() => setEditing(null)} /> : null}
  </section>;
}
function ChargeDrawer({ lease, charge, onClose }) {
  const [form, setForm] = useState({ name: charge.name || "", kind: charge.kind || "utility", amount: charge.amount || "", start_month: charge.start_month?.slice(0, 7) || (lease.status === "draft" ? lease.start_date.slice(0, 7) : monthNow()), end_month: charge.end_month?.slice(0, 7) || "" });
  const errors = useFormErrors();
  const save = useSaveMonthlyCharge();
  const update = (key, value) => { setForm((old) => ({ ...old, [key]: value })); errors.clearError(key); };
  return <FormDrawer title={charge.id ? "Change monthly charge" : "Add monthly charge"} description={charge.can_remove ? "No current invoice includes this charge, so you can correct it here." : "Issued invoices keep their amounts. To change a billed charge, choose a later start month. To stop it, keep its details and set the last month to charge. If an invoice was wrong, void it first, then correct the charge."} onClose={onClose} busy={save.isPending} errors={errors.errors}
    onSubmit={async (event) => { event.preventDefault(); if (!errors.validate({ name: () => form.name.trim() ? "" : "Enter a charge name.", amount: () => /^\d+(?:\.\d{1,2})?$/.test(form.amount) && Number(form.amount) > 0 ? "" : "Enter a positive amount with up to two decimal places.", start_month: () => /^\d{4}-\d{2}$/.test(form.start_month) ? "" : "Choose a start month.", end_month: () => form.end_month && form.end_month < form.start_month ? "Choose the start month or later." : "" }, event.currentTarget)) return;
      try { await save.mutateAsync({ id: charge.id, payload: { ...form, name: form.name.trim(), lease: lease.id, start_month: `${form.start_month}-01`, end_month: form.end_month ? `${form.end_month}-01` : null } }); toast.success("Monthly charge saved."); onClose(); }
      catch (error) { if (!errors.showServerErrors(error.data, Object.keys(form))) toast.error(error.message || "Could not save monthly charge."); }
    }}>
    <div className="dwella-form-grid">
      <Field label="Charge name" required {...errors.fieldProps("name")}><Input value={form.name} maxLength={120} onChange={(_, d) => update("name", d.value)} /></Field>
      <Field label="Type"><Select value={form.kind} onChange={(_, d) => update("kind", d.value)}><option value="utility">Utility</option><option value="other">Other</option></Select></Field>
      <Field label="Monthly amount (ZMW)" required {...errors.fieldProps("amount")}><Input type="number" min="0.01" step="0.01" value={form.amount} onChange={(_, d) => update("amount", d.value)} /></Field>
      <Field label="Start month" required {...errors.fieldProps("start_month")}><Input type="month" value={form.start_month} onChange={(_, d) => update("start_month", d.value)} /></Field>
      <Field label="Last month to charge" hint="Leave blank to continue until the lease ends." {...errors.fieldProps("end_month")}><Input type="month" value={form.end_month} onChange={(_, d) => update("end_month", d.value)} /></Field>
    </div>
  </FormDrawer>;
}
