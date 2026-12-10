import React from "react";
import { Button, Dialog, DialogActions, DialogBody, DialogContent, DialogSurface, DialogTitle, Spinner } from "@fluentui/react-components";
import { useTenantQuery } from "../../Services/queries";
import TenantDrawer from "../../Components/Tenants/TenantDrawer";

// Opens the tenant edit drawer over the current screen, so a missing TPIN,
// address or ID never sends the user away from what they were doing.
export default function CompleteTenantDetails({ tenantId, onClose, onSaved }) {
  const tenant = useTenantQuery(tenantId);
  if (tenant.data) return <TenantDrawer open tenant={tenant.data} onClose={onClose}
    onSaved={data => { onSaved?.(data); onClose(); }} />;
  // Loading and failure get a visible state with a way out; never render nothing.
  return <Dialog open onOpenChange={(_, data) => { if (!data.open) onClose(); }}>
    <DialogSurface><DialogBody>
      <DialogTitle>Tenant details</DialogTitle>
      <DialogContent>{tenant.isError
        ? <p role="alert">Could not load the tenant's details. {tenant.error?.message || "Check your connection and try again."}</p>
        : <div role="status"><Spinner size="tiny" label="Loading tenant details…" labelPosition="after" /></div>}</DialogContent>
      <DialogActions>
        <Button onClick={onClose}>Cancel</Button>
        {tenant.isError && <Button appearance="primary" disabled={tenant.isFetching} onClick={() => tenant.refetch()}>{tenant.isFetching ? "Retrying…" : "Retry"}</Button>}
      </DialogActions>
    </DialogBody></DialogSurface>
  </Dialog>;
}
