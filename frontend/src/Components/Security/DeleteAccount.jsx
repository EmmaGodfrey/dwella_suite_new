import React, { useState } from "react";
import { Button, Checkbox, Field, Input } from "@fluentui/react-components";
import { useNavigate } from "react-router-dom";
import { toast } from "react-toastify";

import { setAuthToken } from "../../Services/apiClient";
import { useDeleteAccount, useDeletionQuery, useKeepAccount } from "../../Services/accountSecurity";
import { queryClient } from "../../Services/queryClient";
import { PageSection } from "../../shared/components";
import { FormModal } from "../../shared/components/FormFlow";
import { formatDate } from "../../shared/format";
import { USER_STORAGE_KEY } from "../../shared/storage";
import { useFormErrors } from "../../shared/useFormErrors";
import "./security.scss";

const EMPTY = { password: "", code: "", close: false };

export default function DeleteAccount() {
  const navigate = useNavigate();
  const { data: state, refetch } = useDeletionQuery();
  const keep = useKeepAccount();
  const remove = useDeleteAccount();
  const errors = useFormErrors();
  const [open, setOpen] = useState(false);
  const [values, setValues] = useState(EMPTY);

  if (!state?.available) return null;

  const closing = state.closes_workspaces;
  const set = (name, value) => { setValues((current) => ({ ...current, [name]: value })); errors.clearError(name); };
  const close = () => { setOpen(false); setValues(EMPTY); errors.clearAll(); remove.reset(); };

  const submit = async (event) => {
    event.preventDefault();
    if (!errors.validate({
      password: () => (values.password ? "" : "Enter your current password."),
      code: () => (!state.needs_code || /^\d{6}$/.test(values.code) ? "" : "Enter your current 6-digit code."),
      close: () => (!closing.length || values.close ? "" : "Confirm that the workspace closes too."),
    }, event.currentTarget)) return;
    try {
      const result = await remove.mutateAsync({
        password: values.password,
        close_workspace: values.close,
        ...(state.needs_code ? { code: values.code } : {}),
      });
      if (!result.deleted) { close(); refetch(); return; }
      setAuthToken(null);
      localStorage.removeItem(USER_STORAGE_KEY);
      queryClient.clear();
      navigate("/login", { replace: true });
      toast.success("Your account is deleted.");
    } catch { /* The form shows the reason. */ }
  };

  if (state.scheduled_for) return (
    <PageSection className="dwella-security-overview" title="Your account will be deleted"
      note={`This happens on ${formatDate(new Date(state.scheduled_for))}. You can use Dwella as usual until then.`}
      actions={<Button appearance="primary" disabled={keep.isPending} onClick={async () => {
        try { await keep.mutateAsync(); toast.success("Your account is staying."); }
        catch (error) { toast.error(error.message || "Could not keep your account. Try again."); }
      }}>Keep my account</Button>}>
      {state.problem ? <p role="status" className="dwella-verification-note">{state.problem}</p> : null}
    </PageSection>
  );

  return (
    <PageSection className="dwella-security-overview" title="Delete account"
      note={state.immediate
        ? "Your account has no payments, leases or signed records, so it is deleted straight away."
        : `Your account has payments, leases or shared records, so it is deleted after ${state.waiting_days} days. You can change your mind until then.`}
      actions={<Button disabled={state.blockers.length > 0} onClick={() => setOpen(true)}>Delete account</Button>}>
      {state.blockers.length ? <ul className="dwella-deletion-blockers">{state.blockers.map((reason) => <li key={reason}>{reason}</li>)}</ul> : null}
      {open ? <FormModal title="Delete your account?" busy={remove.isPending} errors={errors.errors}
        description="Your login, contact details, photo and ID document are removed. Invoices, receipts and signed agreements stay with the property."
        submitLabel="Delete account" pendingLabel="Deleting…" onClose={close} onSubmit={submit}>
        <Field label="Current password" {...errors.fieldProps("password")}><Input type="password" autoComplete="current-password" maxLength={128} value={values.password} onChange={(_, d) => set("password", d.value)} /></Field>
        {state.needs_code ? <Field label="Authenticator code" {...errors.fieldProps("code")}><Input inputMode="numeric" autoComplete="one-time-code" maxLength={6} value={values.code} onChange={(_, d) => set("code", d.value.replace(/\D/g, ""))} /></Field> : null}
        {closing.length ? <Field {...errors.fieldProps("close")}><Checkbox checked={values.close} onChange={(_, d) => set("close", Boolean(d.checked))} label={`Close ${closing.join(", ")} too. I am the only property admin, so its team and tenants lose access.`} /></Field> : null}
        {remove.isError ? <p role="alert">{remove.error.message}</p> : null}
      </FormModal> : null}
    </PageSection>
  );
}
