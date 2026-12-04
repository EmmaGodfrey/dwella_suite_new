import { useMutation, useQuery, useQueryClient } from "@tanstack/react-query";
import { api } from "./apiClient";
import { queryKeys } from "./queryKeys";

const key = (id) => ["settings", "documents", id];

export function useDocumentSettings(id) {
  return useQuery({ queryKey: key(id), queryFn: ({ signal }) => api.get(`/organizations/${id}/`, { signal }), enabled: Boolean(id), retry: false });
}

function useChange(id, mutationFn) {
  const cache = useQueryClient();
  return useMutation({
    mutationFn,
    retry: false,
    onSuccess: async (data) => {
      cache.setQueryData(key(id), data);
      // Receipts and invoices read the workspace's logo and details.
      await Promise.all([
        cache.invalidateQueries({ queryKey: queryKeys.currentUser }),
        cache.invalidateQueries({ queryKey: ["billing"] }),
        cache.invalidateQueries({ queryKey: ["portal"] }),
      ]);
    },
  });
}

export const useSaveDocumentSettings = (id) => useChange(id, (data) => api.patch(`/organizations/${id}/`, data));
export const useUploadLogo = (id) => useChange(id, (file) => {
  const form = new FormData();
  form.append("logo", file);
  return api.post(`/organizations/${id}/logo/`, form);
});
export const useRemoveLogo = (id) => useChange(id, () => api.delete(`/organizations/${id}/logo/`));
