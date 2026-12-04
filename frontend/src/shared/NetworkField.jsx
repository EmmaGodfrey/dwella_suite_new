import React from "react";
import { detectOperator } from "./phone.mjs";
import { networks } from "./payouts";

/** The network a number is on. It is always read from the number; nobody chooses it. */
export default function NetworkField({ phone, label = "Mobile network" }) {
  const detected = detectOperator(phone);
  if (!detected) return null;
  return <p className="dwella-muted-copy" role="status">{label}: <strong>{networks[detected]}</strong> (from the number)</p>;
}
