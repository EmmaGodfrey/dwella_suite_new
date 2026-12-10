export const tenantFields = ["full_name", "phone_number", "email", "national_id", "tpin", "notes",
  "tenant_type", "identity_type", "identity_country", "billing_address", "company_registration",
  "representative_name", "representative_phone", "sponsor_name", "sponsor_phone", "sponsor_relationship", "institution", "student_number"];
const requiredFields = (tenant, rules = tenant.requirements) => rules?.required_fields_by_type?.[tenant.tenant_type || "individual"] || rules?.required_fields || [];
export const tpinRequired = (tenant, rules) => requiredFields(tenant, rules).includes("tpin");
export const missingTenantDetails = (tenant, rules) => requiredFields(tenant, rules).filter(key => !String(tenant[key] || "").trim());
export const detailLabel = key => ({ tpin: "TPIN", national_id: "Identity document number", billing_address: "Billing address",
  representative_name: "Authorised representative", representative_phone: "Representative phone", company_registration: "Company registration",
  full_name: "Full legal name", phone_number: "Phone", identity_country: "Identity issuing country" }[key] || key);
