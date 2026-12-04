import React, { useRef, useState } from "react";
import { Button, Field, Input, Select, Switch } from "@fluentui/react-components";
import { toast } from "react-toastify";
import { useCurrentUserQuery } from "../../Services/queries";
import { resolveMediaUrl } from "../../Services/apiClient";
import { useDocumentSigners } from "../../Services/documents";
import { useDocumentSettings, useRemoveLogo, useSaveDocumentSettings, useUploadLogo } from "../../Services/documentSettings";
import { ACCENT_PRESETS, accentError, logoError, normaliseDocumentSettings as normalise, sameDocumentSettings as sameValues } from "../../shared/documentBranding.mjs";
import { useFormErrors } from "../../shared/useFormErrors";
import { SettingsRow, SettingsSection } from "./index";

const FIELDS = ["document_accent", "document_footer_note", "lease_signatory_name", "lease_signatory_title", "show_dwella_credit", "default_lease_signer"];
const pick = (data) => Object.fromEntries(FIELDS.map((key) => [key, data[key] ?? (key === "show_dwella_credit" ? false : "")]));

function Preview({ organization, draft }) {
  const accent = accentError(draft.document_accent) ? "" : draft.document_accent;
  const address = [organization.address, organization.town].filter(Boolean).join(", ");
  return <div className="document-preview" aria-label="Preview of a document header" style={{ "--document-accent": accent || "#1d417e" }}>
    <div className="document-preview-head">
      <div>
        {organization.logo ? <img src={resolveMediaUrl(organization.logo)} alt="" /> : null}
        <strong style={{ color: accent || undefined }}>{organization.display_name || organization.name}</strong>
        {address ? <span>{address}</span> : null}
        {[organization.email, organization.phone_number].filter(Boolean).length ? <span>{[organization.email, organization.phone_number].filter(Boolean).join(" · ")}</span> : null}
      </div>
      <div className="document-preview-title"><span>RECEIPT</span><strong>RCT-0001</strong></div>
    </div>
    <hr />
    <div className="document-preview-foot">
      <span>{draft.document_footer_note}</span>
      <span>{draft.show_dwella_credit ? "Issued via Dwella · RCT-0001" : "RCT-0001"}</span>
    </div>
  </div>;
}

export default function DocumentSettings() {
  const user = useCurrentUserQuery();
  const id = user.data?.access?.organization_id;
  const query = useDocumentSettings(id);
  if (query.isPending) return <SettingsSection title="Documents" note="Loading document settings…" />;
  if (query.isError) return <SettingsSection title="Documents" note="Document settings could not be loaded."
    actions={<Button onClick={() => query.refetch()}>Try again</Button>} />;
  return <DocumentForm key={id} id={id} organization={query.data} />;
}

function DocumentForm({ id, organization }) {
  const initial = pick(organization);
  const [draft, setDraft] = useState(initial);
  const [logoMessage, setLogoMessage] = useState("");
  const file = useRef(null);
  const save = useSaveDocumentSettings(id);
  const signers = useDocumentSigners();
  const upload = useUploadLogo(id);
  const remove = useRemoveLogo(id);
  const { validate, clearError, fieldProps, showServerErrors } = useFormErrors();
  const dirty = !sameValues(draft, initial);
  const change = (name, value) => { setDraft((current) => ({ ...current, [name]: value })); clearError(name); };

  const chooseLogo = async (event) => {
    const chosen = event.target.files?.[0];
    event.target.value = "";
    const problem = logoError(chosen);
    setLogoMessage(problem);
    if (!chosen || problem) return;
    try {
      await upload.mutateAsync(chosen);
      toast.success("Logo saved. New documents will use it.");
    } catch (error) {
      setLogoMessage(error.message || "The logo could not be saved.");
    }
  };
  const removeLogo = async () => {
    setLogoMessage("");
    try {
      await remove.mutateAsync();
      toast.success("Logo removed. Documents already issued keep theirs.");
    } catch (error) {
      setLogoMessage(error.message || "The logo could not be removed.");
    }
  };
  const submit = async (event) => {
    event.preventDefault();
    if (save.isPending || !dirty) return;
    if (!validate({ document_accent: () => accentError(draft.document_accent) }, event.currentTarget)) return;
    const sent = normalise(draft);
    try {
      await save.mutateAsync({ ...sent, default_lease_signer: sent.default_lease_signer ? Number(sent.default_lease_signer) : null });
      // Show what was stored, unless the person has already kept typing: never discard that.
      setDraft((current) => (sameValues(current, sent) ? sent : current));
      toast.success("Document settings saved. New documents will use them.");
    } catch (error) {
      showServerErrors(error.data, FIELDS);
    }
  };
  const busy = save.isPending || upload.isPending || remove.isPending;
  return <form noValidate onSubmit={submit}>
    <SettingsSection title="Documents" note="How your invoices, receipts, statements and leases look. Documents already issued never change.">
      <SettingsRow label="Logo" note="PNG, JPEG or WebP, up to 2 MB. Shown at the top of every document.">
        <div className="document-logo">
          {organization.logo ? <img src={resolveMediaUrl(organization.logo)} alt={`${organization.display_name || organization.name} logo`} /> : <span className="document-logo-empty">No logo yet</span>}
          <input ref={file} type="file" hidden accept="image/png,image/jpeg,image/webp" onChange={chooseLogo} />
          <Button disabled={busy} onClick={() => file.current?.click()}>{upload.isPending ? "Uploading…" : organization.logo ? "Replace logo" : "Upload logo"}</Button>
          {organization.logo ? <Button appearance="subtle" disabled={busy} onClick={removeLogo}>Remove</Button> : null}
        </div>
        {logoMessage ? <p role="alert" className="dwella-alert danger">{logoMessage}</p> : null}
      </SettingsRow>
      <SettingsRow label="Accent colour" note="Used for headings and rules. Text stays dark so documents print clearly.">
        <div className="document-accent">
          <div className="document-swatches" role="group" aria-label="Accent colour presets">
            {ACCENT_PRESETS.map((preset) => <button type="button" key={preset.value} title={preset.label} aria-label={preset.label}
              aria-pressed={draft.document_accent === preset.value} style={{ background: preset.value }} onClick={() => change("document_accent", preset.value)} />)}
          </div>
          <Field label="Custom colour" hint="For example #1d417e. Leave empty for the Dwella default." {...fieldProps("document_accent")}>
            <Input value={draft.document_accent} maxLength={7} onChange={(_, data) => change("document_accent", data.value)} placeholder="#1d417e" />
          </Field>
          {draft.document_accent ? <Button appearance="subtle" size="small" onClick={() => change("document_accent", "")}>Use the default colour</Button> : null}
        </div>
      </SettingsRow>
      <SettingsRow label="Footer note" note="One short line at the foot of each page, for example “Thank you for renting with us”.">
        <Field {...fieldProps("document_footer_note")}>
          <Input value={draft.document_footer_note} maxLength={160} onChange={(_, data) => change("document_footer_note", data.value)} />
        </Field>
      </SettingsRow>
      <SettingsRow label="Default lease signer" note="Pre-selected when a lease is prepared. Any lease can choose someone else.">
        <Field {...fieldProps("default_lease_signer")}>
          <Select value={String(draft.default_lease_signer || "")} onChange={(_, data) => change("default_lease_signer", data.value)}>
            <option value="">No default: choose each time</option>
            {signers.data?.map((signer) => <option key={signer.id} value={signer.id}>{signer.name} · {signer.email}</option>)}
          </Select>
        </Field>
      </SettingsRow>
      <SettingsRow label="Lease signatory" note="Printed under the landlord's signature line on leases. A lease can override it.">
        <div className="dwella-form-grid">
          <Field label="Name" {...fieldProps("lease_signatory_name")}><Input value={draft.lease_signatory_name} maxLength={120} onChange={(_, data) => change("lease_signatory_name", data.value)} /></Field>
          <Field label="Title" {...fieldProps("lease_signatory_title")}><Input value={draft.lease_signatory_title} maxLength={120} onChange={(_, data) => change("lease_signatory_title", data.value)} /></Field>
        </div>
      </SettingsRow>
      <SettingsRow label="Show “Issued via Dwella”" note="Off by default. When off, documents carry only your name and details.">
        <Switch aria-label="Show Issued via Dwella on documents" checked={draft.show_dwella_credit} onChange={(_, data) => change("show_dwella_credit", data.checked)} />
      </SettingsRow>
      <Preview organization={organization} draft={draft} />
      <footer className="settings-save">
        <span>Your name, address, email, phone and TPIN come from Workspace details and e-invoicing.</span>
        <Button type="button" disabled={busy || !dirty} onClick={() => setDraft(initial)}>Reset</Button>
        <Button type="submit" appearance="primary" disabled={busy || !dirty}>{save.isPending ? "Saving…" : "Save changes"}</Button>
      </footer>
    </SettingsSection>
  </form>;
}
