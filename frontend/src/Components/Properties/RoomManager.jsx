import React, { useState } from "react";
import { Button, Field, Input, Select } from "@fluentui/react-components";
import { toast } from "react-toastify";
import { useRooms, useSaveRoom, useAddBeds, useDeleteRoom } from "../../Services/rentals";
import { FormDrawer } from "../../shared/components/FormFlow";
import ConfirmRemove from "../../shared/components/ConfirmRemove";
import { useFormErrors } from "../../shared/useFormErrors";
import { bedNames } from "../../shared/rentalInventory.mjs";
import { formatMoney } from "../../shared/format";

export default function RoomManager({ property, onClose }) {
  const [page, setPage] = useState(1);
  const [search, setSearch] = useState("");
  const [editing, setEditing] = useState(null);
  const [name, setName] = useState("");
  const [arrangement, setArrangement] = useState("beds");
  const [adding, setAdding] = useState(null);
  const rooms = useRooms({ property: property.id, page, page_size: 20, search });
  const save = useSaveRoom();
  const remove = useDeleteRoom();
  const errors = useFormErrors();
  if (adding) return <AddBeds room={adding} onClose={() => setAdding(null)} />;
  return <FormDrawer title={`Rooms · ${property.name}`} description="Group separately rented beds by physical room, or let the whole room as one unit."
    onClose={onClose} busy={save.isPending} errors={errors.errors} submitLabel={editing ? "Save room" : "Add room"}
    onSubmit={async (event) => { event.preventDefault(); if (!errors.validate({ name: () => name.trim() ? "" : "Enter a room name." }, event.currentTarget)) return;
      try { await save.mutateAsync({ id: editing?.id, payload: { name: name.trim(), arrangement, property: property.id } }); toast.success(editing ? "Room updated." : "Room added."); setName(""); setEditing(null); }
      catch (error) { if (!errors.showServerErrors(error.data, ["name", "arrangement"])) toast.error(error.message); }
    }}>
    <div className="dwella-form-grid">
      <Field label="Room name" required {...errors.fieldProps("name")}><Input value={name} maxLength={80} placeholder="e.g. Room 1" onChange={(_, d) => { setName(d.value); errors.clearError("name"); }} /></Field>
      <Field label="Rental arrangement" hint={editing ? "The arrangement stays fixed." : undefined}><Select value={arrangement} disabled={Boolean(editing)} onChange={(_, d) => setArrangement(d.value)}><option value="beds">Separate bed spaces</option><option value="whole_room">Whole room</option></Select></Field>
    </div>
    {editing ? <Button onClick={() => { setEditing(null); setName(""); setArrangement("beds"); }}>Cancel rename</Button> : null}
    <section className="dwella-form-section">
      <h3>Existing rooms</h3>
      <Field label="Find a room"><Input value={search} onChange={(_, d) => { setSearch(d.value); setPage(1); }} /></Field>
      {rooms.isPending ? <p role="status">Loading rooms…</p> : rooms.isError ? <p role="alert">Could not load rooms. <Button onClick={() => rooms.refetch()}>Retry</Button></p> : !rooms.data.results.length ? <p>No rooms yet. Add the first room above.</p> : <ul className="dwella-room-list">{rooms.data.results.map((room) => <li key={room.id}>
        <div><strong>{room.name}</strong><small>{room.arrangement === "beds" ? "Separate bed spaces" : "Whole room"} · {room.units_count} units</small></div>
        <div><Button size="small" onClick={() => { setEditing(room); setName(room.name); setArrangement(room.arrangement); }}>Rename</Button>
          {room.arrangement === "beds" ? <Button size="small" onClick={() => setAdding(room)}>Add beds</Button> : null}
          {room.units_count === 0 ? <ConfirmRemove name={room.name} id={room.id} mutation={remove} success="Room removed." onRemoved={() => { setPage(1); if (editing?.id === room.id) { setEditing(null); setName(""); setArrangement("beds"); } }} /> : null}</div>
      </li>)}</ul>}
      {rooms.data?.pagination?.total_pages > 1 ? <div className="dwella-inline-actions"><Button disabled={page <= 1} onClick={() => setPage(page - 1)}>Previous rooms</Button><span>Page {page}</span><Button disabled={page >= rooms.data.pagination.total_pages} onClick={() => setPage(page + 1)}>Next rooms</Button></div> : null}
    </section>
  </FormDrawer>;
}
function AddBeds({ room, onClose }) {
  const [first, setFirst] = useState("1");
  const [count, setCount] = useState("4");
  const [amount, setAmount] = useState("");
  const [review, setReview] = useState(null);
  const [error, setError] = useState("");
  const save = useAddBeds();
  const names = bedNames(room.name, first, count);
  const signature = JSON.stringify([names, amount]);
  const reviewed = review?.signature === signature;
  return <FormDrawer title={`Add beds · ${room.name}`} onClose={onClose} busy={save.isPending} submitLabel={reviewed ? `Create ${names.length} bed spaces` : "Review bed spaces"}
    onSubmit={async (event) => { event.preventDefault(); if (!names.length || !Number.isFinite(Number(amount)) || Number(amount) <= 0 || !/^\d+(?:\.\d{1,2})?$/.test(amount)) { setError("Choose 1–50 beds, a positive starting number and a valid monthly rent."); return; }
      try { const result = await save.mutateAsync({ room: room.id, names, rent_amount: amount, confirm: reviewed }); if (result.created) { toast.success(`${result.count} bed spaces created.`); onClose(); } else setReview({ signature, ...result }); setError(""); } catch (failure) { setError(failure.message || "Could not create bed spaces."); setReview(null); }
    }}>
    <div className="dwella-form-grid">
      <Field label="First bed number"><Input type="number" min={1} value={first} onChange={(_, d) => { setFirst(d.value); setReview(null); }} /></Field>
      <Field label="Number of beds"><Input type="number" min={1} max={50} value={count} onChange={(_, d) => { setCount(d.value); setReview(null); }} /></Field>
      <Field label="Monthly rent per bed (ZMW)" required><Input type="number" min="0.01" step="0.01" value={amount} onChange={(_, d) => { setAmount(d.value); setReview(null); }} /></Field>
    </div>
    {error ? <p role="alert" className="dwella-alert danger">{error}</p> : null}
    {reviewed ? <section className="dwella-form-section"><h3>Review {review.count} new units</h3><p>Each bed counts as one unit. Monthly rent: {formatMoney(amount)} per bed.</p><ul>{review.names.map((name) => <li key={name}>{name}</li>)}</ul></section> : null}
  </FormDrawer>;
}
