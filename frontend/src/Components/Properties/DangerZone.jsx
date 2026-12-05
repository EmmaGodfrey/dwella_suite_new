import React, { useState } from "react";
import { Button, Field, Input } from "@fluentui/react-components";
import { toast } from "react-toastify";
import { useLifecycleMutation } from "../../Services/mutations";
import { useConnectionsQuery, useCurrentUserQuery } from "../../Services/queries";
import { getUserAccess } from "../../shared/access";

const plural = (count, one, many) => `${count} ${count === 1 ? one : many}`;

// Archive or delete a property or unit. Only a workspace admin sees it. A record with leases,
// invoices or repairs can only be archived (hidden, history kept); an empty one can be deleted.
export default function DangerZone({ kind, record, onChanged }) {
  const user = useCurrentUserQuery();
  const admin = Boolean(getUserAccess(user.data).is_property_admin);
  const archived = record.is_active === false;
  const connections = useConnectionsQuery(kind, admin && record.id ? record.id : null);
  const [deleting, setDeleting] = useState(false);
  const [typed, setTyped] = useState("");
  const [error, setError] = useState("");
  const run = useLifecycleMutation(kind, {
    onSuccess: (_, { action }) => {
      toast.success({ archive: "Archived. It is hidden from lists; its history is kept.",
        restore: "Restored.", delete: "Deleted." }[action]);
      setDeleting(false);
      onChanged?.(action);
    },
    onError: (failure) => setError(failure.data?.detail || failure.message || "That could not be done."),
  });
  if (!admin || !record.id) return null;
  const data = connections.data;
  const label = kind === "unit" ? "unit" : "property";
  const history = data ? [
    data.leases ? plural(data.leases, "lease", "leases") : "",
    data.invoices ? plural(data.invoices, "invoice", "invoices") : "",
    data.repairs ? plural(data.repairs, "repair request", "repair requests") : "",
  ].filter(Boolean) : [];
  const go = (action) => { setError(""); run.mutate({ id: record.id, action }); };
  const confirmed = typed.trim() === record.name;

  return (
    <section className="dwella-danger-zone" aria-label={`Archive or delete this ${label}`}>
      <h3>Archive or delete</h3>
      {connections.isLoading ? <p role="status">Checking what is attached…</p> : null}
      {connections.isError ? <p role="alert">Could not check what is attached. <Button size="small" onClick={() => connections.refetch()}>Retry</Button></p> : null}
      {data ? <p>{history.length
        ? `This ${label} has ${history.join(", ")}, so it can be archived but not deleted.`
        : `Nothing is attached to this ${label}, so it can be deleted.`}</p> : null}
      {error ? <p role="alert" className="dwella-alert danger">{error}</p> : null}
      <div className="dwella-danger-actions">
        {archived ? <Button disabled={run.isPending} onClick={() => go("restore")}>Restore {label}</Button> : null}
        {data && !archived ? (
          <Button disabled={run.isPending || !data.can_archive} onClick={() => go("archive")}>Archive {label}</Button>
        ) : null}
        {data?.can_delete ? <Button appearance="outline" disabled={run.isPending} onClick={() => setDeleting(true)}>Delete {label}</Button> : null}
      </div>
      {data && !data.can_archive && !archived
        ? <p className="dwella-muted-copy">A lease is draft, awaiting signature or active. End or move it first, then archive.</p> : null}
      {deleting ? (
        <div role="group" aria-label="Confirm delete" className="dwella-danger-confirm">
          <Field label={`Type "${record.name}" to delete it. This cannot be undone.`}>
            <Input value={typed} onChange={(_, d) => setTyped(d.value)} />
          </Field>
          <div className="dwella-danger-actions">
            <Button onClick={() => { setDeleting(false); setTyped(""); }}>Keep it</Button>
            <Button appearance="primary" disabled={!confirmed || run.isPending} onClick={() => go("delete")}>
              {run.isPending ? "Deleting…" : "Delete for good"}
            </Button>
          </div>
        </div>
      ) : null}
    </section>
  );
}
