import React, { useState } from "react";
import { Field, Input } from "@fluentui/react-components";
import { toast } from "react-toastify";

import { useExtendLeaseMutation } from "../../Services/mutations";
import { FormDrawer } from "../../shared/components/FormFlow";
import { formatDate, parseDate, toIsoDate } from "../../shared/format";
import { useFormErrors } from "../../shared/useFormErrors";

const FIELDS = ["end_date", "reason"];

const addMonths = (iso, months) => {
  const date = parseDate(iso);
  // Clamp the day so 31 January + 1 month is the end of February, not March.
  const lastDay = new Date(date.getFullYear(), date.getMonth() + months + 1, 0).getDate();
  return toIsoDate(new Date(date.getFullYear(), date.getMonth() + months, Math.min(date.getDate(), lastDay)));
};

// Pushes the end date of the running lease later. Rent and terms stay as they
// are; the change is recorded with who made it and the old and new dates.
export default function ExtendLeaseDrawer({ lease, onClose, onSaved }) {
  const [endDate, setEndDate] = useState(() => addMonths(lease.end_date, 6));
  const [reason, setReason] = useState("");
  const { errors, validate, clearError, fieldProps, showServerErrors } = useFormErrors();
  const mutation = useExtendLeaseMutation({
    onSuccess: (data) => {
      toast.success(`${data.reference} now runs to ${formatDate(data.end_date)}.`);
      onSaved?.(data);
    },
    onError: (error) => {
      if (!showServerErrors(error.data, FIELDS)) toast.error(error.message || "Could not extend the lease.");
    },
  });

  const submit = (event) => {
    event.preventDefault();
    if (mutation.isPending) return;
    const rules = {
      end_date: () => (!endDate ? "Choose the new end date." : endDate <= lease.end_date ? "Choose a date after the current end date." : ""),
    };
    if (!validate(rules, event.currentTarget)) return;
    mutation.mutate({ id: lease.id, payload: { end_date: endDate, reason: reason.trim() } });
  };

  return (
    <FormDrawer
      title={`Extend ${lease.reference}`}
      description={`${lease.tenant_name} · ${lease.unit_name}, ${lease.property_name}`}
      onSubmit={submit}
      onClose={onClose}
      errors={errors}
      busy={mutation.isPending}
      submitLabel="Extend lease"
      pendingLabel="Extending…"
      notice={
        <p className="dwella-muted-copy">
          Only the end date changes. Rent and the other terms stay the same, and the change is recorded in the audit log.
          {" "}An agreement still waiting for signatures will need a new version.
        </p>
      }
    >
      <section className="dwella-form-section">
        <dl className="dwella-detail-list dwella-renewal-current">
          <div><dt>Current term</dt><dd>{formatDate(lease.start_date)} – {formatDate(lease.end_date)}</dd></div>
        </dl>
        <div className="dwella-form-grid">
          <Field label="New end date" required {...fieldProps("end_date")}>
            <Input
              type="date"
              value={endDate}
              min={toIsoDate(new Date(parseDate(lease.end_date).getTime() + 86400000))}
              onChange={(_, d) => { setEndDate(d.value); clearError("end_date"); }}
            />
          </Field>
          <Field label="Reason (optional)" {...fieldProps("reason")}>
            <Input value={reason} maxLength={200} placeholder="e.g. Tenant asked for 6 more months" onChange={(_, d) => setReason(d.value)} />
          </Field>
        </div>
      </section>
    </FormDrawer>
  );
}
