export function historyErrors(tenant, rows, today) {
  const errors = [];
  if (!tenant) errors.push("Choose a tenant.");
  if (!rows.length || rows.length > 36) errors.push("Add between 1 and 36 months.");
  const seen = new Set();
  rows.forEach((row, index) => {
    const prefix = `Row ${index + 1}: `;
    if (!/^\d{4}-(0[1-9]|1[0-2])$/.test(row.month)) errors.push(prefix + "Choose a valid month.");
    if (seen.has(row.month)) errors.push(prefix + "This month is listed twice.");
    seen.add(row.month);
    if (!/^\d+(\.\d{1,2})?$/.test(row.amount) || Number(row.amount) <= 0 || Number(row.amount) >= 1e10)
      errors.push(prefix + "Enter an amount above zero with at most two decimal places.");
    if (!/^\d{4}-\d{2}-\d{2}$/.test(row.paid_on) || row.paid_on > today ||
      Number.isNaN(Date.parse(row.paid_on)) || new Date(row.paid_on).toISOString().slice(0, 10) !== row.paid_on)
      errors.push(prefix + "Choose a valid payment date, up to today.");
    if (!["cash", "mobile_money", "bank_transfer", "card", "cheque"].includes(row.method)) errors.push(prefix + "Choose a payment method.");
    if ((row.reference || "").length > 80 || (row.notes || "").length > 2000) errors.push(prefix + "Shorten the reference or note.");
  });
  return errors;
}
