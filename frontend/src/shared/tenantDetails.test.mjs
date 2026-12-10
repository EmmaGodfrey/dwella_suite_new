import test from "node:test";
import assert from "node:assert/strict";
import { missingTenantDetails } from "./tenantDetails.mjs";
import { correctionCsv } from "./importCorrections.mjs";
const requirements = { required_fields_by_type: { individual: ["full_name", "phone_number", "billing_address", "national_id", "identity_country"], company: ["full_name", "phone_number", "billing_address", "tpin", "company_registration", "representative_name", "representative_phone"] } };

test("individual and company checklists use their own identity requirements", () => {
  const person = { requirements, full_name: "Jane Banda", phone_number: "+260971234567", tpin: "", billing_address: "Plot 1", national_id: "P1", identity_country: "MW" };
  assert.deepEqual(missingTenantDetails(person), []);
  assert.deepEqual(missingTenantDetails({ ...person, tenant_type: "company" }), ["tpin", "company_registration", "representative_name", "representative_phone"]);
});
test("only companies need a TPIN, whatever an individual's identity document", () => {
  const person = { requirements, full_name: "Chanda M", phone_number: "+260971234567", billing_address: "Hostel 2", national_id: "S123", identity_type: "student_id", identity_country: "ZM", tpin: "" };
  assert.deepEqual(missingTenantDetails(person), []);
  for (const identity_type of ["nrc", "passport", "other"]) assert.deepEqual(missingTenantDetails({ ...person, identity_type }), []);
  assert.deepEqual(missingTenantDetails({ ...person, national_id: "" }), ["national_id"]);
  assert.deepEqual(missingTenantDetails({ ...person, identity_country: "" }), ["identity_country"]);
});
test("foreign individuals keep optional TPINs while identity country stays required", () => {
  const person = { requirements, full_name: "James W", phone_number: "+447700900123", billing_address: "London", national_id: "GBR1", identity_type: "passport", identity_country: "GB", tpin: "" };
  assert.deepEqual(missingTenantDetails(person), []);
  assert.deepEqual(missingTenantDetails({ ...person, identity_country: "zm" }), []);
  assert.deepEqual(missingTenantDetails({ ...person, identity_type: "nrc" }), []);
  assert.deepEqual(missingTenantDetails({ ...person, identity_country: "" }), ["identity_country"]);
});
test("correction download retains text IDs and neutralises spreadsheet formulas", () => {
  const csv = correctionCsv([{status:"invalid",values:{full_name:"=HYPERLINK(1)",tpin:"0123456789"}},{status:"ready",values:{full_name:"Already imported"}}]);
  assert.match(csv, /"'=HYPERLINK\(1\)"/);
  assert.match(csv, /"0123456789"/);
  assert.ok(!csv.includes("Already imported"));
});
