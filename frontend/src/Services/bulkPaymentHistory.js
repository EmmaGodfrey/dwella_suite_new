import { useMutation } from "@tanstack/react-query";
import { api } from "./apiClient";
import { refreshPaymentRecords } from "./payments";

export const useBulkHistoryPreview = () => useMutation({
  mutationFn: (data) => api.post("/billing/payments/history/bulk/preview/", data), retry: false,
});
export const useRecordBulkHistory = () => useMutation({
  mutationFn: (data) => api.post("/billing/payments/history/bulk/record/", data), retry: false,
  onSuccess: refreshPaymentRecords,
});
export const useBulkHistoryFile = () => useMutation({
  mutationFn: (file) => {
    const body = new FormData(); body.append("file", file);
    return api.post("/billing/payments/history/bulk/file/", body);
  }, retry: false,
});
