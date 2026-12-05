import { useMutation } from "@tanstack/react-query";
import { api } from "./apiClient";
import { refreshPaymentRecords } from "./payments";

export const useHistoryPreview = () => useMutation({
  mutationFn: (data) => api.post("/billing/payments/history/preview/", data), retry: false,
});
export const useRecordHistory = () => useMutation({
  mutationFn: (data) => api.post("/billing/payments/history/", data), retry: false,
  onSuccess: refreshPaymentRecords,
});
export const useHistoryFile = () => useMutation({
  mutationFn: (file) => { const body = new FormData(); body.append("file", file); return api.post("/billing/payments/history/file/", body); },
  retry: false,
});
