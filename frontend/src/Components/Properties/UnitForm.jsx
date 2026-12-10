import React, { useState } from "react";
import { Button, Combobox, Dropdown, Field, Input, Option, Select, Textarea } from "@fluentui/react-components";
import { toast } from "react-toastify";
import { useSaveUnitMutation } from "../../Services/mutations";
import { useFormErrors } from "../../shared/useFormErrors";
import DangerZone from "./DangerZone";
import { useRooms } from "../../Services/rentals";
import { unitKinds } from "../../shared/rentalInventory.mjs";

const statuses = [
  { value: "vacant", label: "Vacant" },
  { value: "occupied", label: "Occupied" },
  { value: "reserved", label: "Reserved" },
  { value: "maintenance", label: "Maintenance" },
];

export default function UnitForm({ propertyId, unit, onClose, onSaved, onLifecycle }) {
  const [form, setForm] = useState({
    name: unit?.name || "",
    rent_amount: unit?.rent_amount || "",
    occupancy_status: unit?.occupancy_status || "vacant",
    bedrooms: String(unit?.bedrooms ?? 0),
    bathrooms: String(unit?.bathrooms ?? 0),
    notes: unit?.notes || "",
    unit_kind: unit?.unit_kind || "unspecified",
    room_group: unit?.room_group || null,
  });
  const [roomSearch, setRoomSearch] = useState(unit?.room_name || "");
  const grouped = ["room", "bed_space"].includes(form.unit_kind);
  const rooms = useRooms({ property: propertyId, arrangement: form.unit_kind === "bed_space" ? "beds" : "whole_room", search: roomSearch, page_size: 50 }, { enabled: grouped });
  const { validate, clearError, fieldProps, showServerErrors } = useFormErrors();
  const mutation = useSaveUnitMutation({
    onSuccess: () => {
      toast.success(unit ? "Unit updated." : "Unit added.");
      onSaved();
    },
    onError: (error) => { if (!showServerErrors(error.data, Object.keys(form))) toast.error(error.message || "Could not save unit."); },
  });
  const update = (key, value) => {
    setForm((current) => ({ ...current, [key]: value }));
    clearError(key);
  };
  const submit = (event) => {
    event.preventDefault();
    if (mutation.isPending) return;
    if (!validate({
      name: () => form.name.trim() ? "" : "Unit name is required.",
      rent_amount: () => Number.isFinite(Number(form.rent_amount)) && Number(form.rent_amount) >= 0 && form.rent_amount !== ""
        ? "" : "Enter a valid monthly rent.",
      bedrooms: () => form.bedrooms !== "" && Number.isInteger(Number(form.bedrooms)) && Number(form.bedrooms) >= 0
        ? "" : "Enter a whole number of bedrooms.",
      bathrooms: () => form.bathrooms !== "" && Number.isFinite(Number(form.bathrooms)) && Number(form.bathrooms) >= 0
        ? "" : "Enter a valid number of bathrooms.",
      room_group: () => form.unit_kind === "bed_space" && !form.room_group ? "Choose the physical room for this bed space." : "",
    }, event.currentTarget)) return;
    mutation.mutate({
      id: unit?.id,
      payload: {
        ...form,
        name: form.name.trim(),
        rent_amount: form.rent_amount,
        notes: form.notes.trim(),
        ...(unit ? {} : { property: propertyId }),
      },
    });
  };

  return (
    <form className="dwella-unit-form" onSubmit={submit} noValidate>
      <div className="dwella-unit-form-heading">
        <div>
          <h4>{unit ? `Edit ${unit.name}` : "Add a unit"}</h4>
          <p>Keep rent and availability current for this property.</p>
        </div>
      </div>
      <fieldset disabled={mutation.isPending}>
        <div className="dwella-unit-form-grid">
          <Field label="Unit type"><Select value={form.unit_kind} onChange={(_, d) => { update("unit_kind", d.value); update("room_group", null); setRoomSearch(""); }}>
            {unitKinds.map(([value, label]) => <option key={value} value={value}>{label}</option>)}
          </Select></Field>
          {grouped ? <Field label="Physical room" required={form.unit_kind === "bed_space"} hint="Create rooms using Manage rooms. Search by room name." {...fieldProps("room_group")}>
            <Combobox value={roomSearch} selectedOptions={form.room_group ? [form.room_group] : []} placeholder="Find a room" onChange={(e) => { setRoomSearch(e.target.value); update("room_group", null); }} onOptionSelect={(_, d) => { update("room_group", d.optionValue || null); setRoomSearch(d.optionText || ""); }}>
              {rooms.data?.results?.map((room) => <Option key={room.id} value={room.id}>{room.name}</Option>)}
            </Combobox>
            {rooms.isFetching ? <small role="status">Loading rooms…</small> : rooms.isError ? <span role="alert">Could not load rooms. <Button size="small" onClick={() => rooms.refetch()}>Retry</Button></span> : !rooms.data?.results?.length ? <small>No matching rooms.</small> : null}
          </Field> : null}
          <Field label="Unit name" required {...fieldProps("name")}>
            <Input value={form.name} maxLength={80} placeholder="e.g. A1" onChange={(_, d) => update("name", d.value)} />
          </Field>
          <Field label="Monthly rent (ZMW)" required {...fieldProps("rent_amount")}>
            <Input type="number" min="0" step="0.01" value={form.rent_amount} onChange={(_, d) => update("rent_amount", d.value)} />
          </Field>
          <Field label="Availability">
            <Dropdown selectedOptions={[form.occupancy_status]} value={statuses.find((s) => s.value === form.occupancy_status)?.label} onOptionSelect={(_, d) => update("occupancy_status", d.optionValue)}>
              {statuses.map((status) => <Option key={status.value} value={status.value}>{status.label}</Option>)}
            </Dropdown>
          </Field>
          <Field label="Bedrooms" {...fieldProps("bedrooms")}>
            <Input type="number" min="0" step="1" value={form.bedrooms} onChange={(_, d) => update("bedrooms", d.value)} />
          </Field>
          <Field label="Bathrooms" {...fieldProps("bathrooms")}>
            <Input type="number" min="0" step="0.5" value={form.bathrooms} onChange={(_, d) => update("bathrooms", d.value)} />
          </Field>
          <Field label="Notes" className="dwella-unit-form-wide">
            <Textarea rows={2} value={form.notes} onChange={(_, d) => update("notes", d.value)} />
          </Field>
        </div>
      </fieldset>
      {unit ? <DangerZone kind="unit" record={unit} onChanged={onLifecycle} /> : null}
      <div className="dwella-unit-form-actions">
        <Button type="button" onClick={onClose} disabled={mutation.isPending}>Cancel</Button>
        <Button type="submit" appearance="primary" disabled={mutation.isPending}>
          {mutation.isPending ? "Saving..." : unit ? "Save changes" : "Add unit"}
        </Button>
      </div>
    </form>
  );
}
