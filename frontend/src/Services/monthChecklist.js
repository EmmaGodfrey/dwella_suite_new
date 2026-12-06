import { useMutation, useQuery } from "@tanstack/react-query";
import { api } from "./apiClient";
import { refreshPaymentRecords } from "./payments";

// One property's tenancies for one month. Kept under ["billing"] so recording any
// payment refreshes it.
export const useMonthSheet = (property, month) => useQuery({
  queryKey: ["billing", "month-sheet", property, month],
  queryFn: () => api.get(`/billing/payments/month/?${new URLSearchParams({ property, month })}`),
  enabled: Boolean(property && /^\d{4}-\d{2}$/.test(month || "")),
});
export const useMonthPreview = () => useMutation({
  mutationFn: (data) => api.post("/billing/payments/month/preview/", data), retry: false,
});
export const useRecordMonth = () => useMutation({
  mutationFn: (data) => api.post("/billing/payments/month/record/", data), retry: false,
  onSuccess: refreshPaymentRecords,
});
