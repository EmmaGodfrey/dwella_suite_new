import React, { useState } from "react";
import { Button } from "@fluentui/react-components";
import { toast } from "react-toastify";
import { useCurrentUserQuery } from "../../Services/queries";
import { useRentalWorkspace, useSaveRentalWorkspace } from "../../Services/rentals";
import RentalProfileFields from "../../shared/components/RentalProfileFields";
import { SettingsSection } from "./index";

export default function RentalSettings() {
  const user = useCurrentUserQuery();
  const id = user.data?.access?.organization_id;
  const query = useRentalWorkspace(id);
  if (query.isPending) return <SettingsSection title="Rental defaults" note="Loading rental defaults…" />;
  if (query.isError) return <SettingsSection title="Rental defaults" note="Could not load rental defaults." actions={<Button onClick={() => query.refetch()}>Try again</Button>} />;
  return <RentalForm key={`${id}-${query.data.updated_at}`} id={id} organization={query.data} />;
}
function RentalForm({ id, organization }) {
  const [draft, setDraft] = useState(organization.rental_profile || {});
  const save = useSaveRentalWorkspace(id);
  const dirty = JSON.stringify(draft) !== JSON.stringify(organization.rental_profile || {});
  return <SettingsSection title="Rental defaults" note="Properties inherit these settings unless a property admin chooses an override.">
    <form onSubmit={async (event) => { event.preventDefault(); if (!dirty || save.isPending) return; try { await save.mutateAsync({ rental_profile: draft }); toast.success("Rental defaults saved."); } catch { /* Errors stay visible below. */ } }}>
      <fieldset disabled={save.isPending}><RentalProfileFields value={draft} onChange={setDraft} presets={organization.rental_presets} defaults={organization.rental_settings} /></fieldset>
      {save.isError ? <p role="alert" className="dwella-alert danger">{save.error.message || "Could not save. Your edits are kept."}</p> : null}
      <Button appearance="primary" type="submit" disabled={!dirty || save.isPending}>{save.isPending ? "Saving…" : "Save rental defaults"}</Button>
    </form>
  </SettingsSection>;
}
