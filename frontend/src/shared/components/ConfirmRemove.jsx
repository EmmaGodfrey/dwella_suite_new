import React, { useState } from "react";
import { Button } from "@fluentui/react-components";
import { toast } from "react-toastify";

/** A small Remove button that asks once, in place, before deleting a list row. */
export default function ConfirmRemove({ name, mutation, id, success, onRemoved }) {
  const [asking, setAsking] = useState(false);
  if (!asking) return <Button size="small" appearance="subtle" aria-label={`Remove ${name}`} onClick={() => setAsking(true)}>Remove</Button>;
  const remove = async () => {
    try { await mutation.mutateAsync(id); toast.success(success); onRemoved?.(); }
    catch (error) { toast.error(error.message || "Could not remove this."); setAsking(false); }
  };
  return <span role="group" aria-label={`Confirm removing ${name}`} className="dwella-confirm-remove">
    <span>Remove {name}?</span>
    <Button size="small" autoFocus disabled={mutation.isPending} onClick={() => setAsking(false)}>Keep</Button>
    <Button size="small" appearance="primary" disabled={mutation.isPending} onClick={remove}>{mutation.isPending ? "Removing…" : "Yes, remove"}</Button>
  </span>;
}
