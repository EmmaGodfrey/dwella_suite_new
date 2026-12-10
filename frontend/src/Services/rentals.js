import { useMutation, useQuery, useQueryClient } from "@tanstack/react-query";
import { api } from "./apiClient";
import { toSearchParams } from "./queries";
import { queryKeys } from "./queryKeys";

export function useRentalWorkspace(id, options = {}) {
  return useQuery({ queryKey: queryKeys.organization(id), queryFn: ({ signal }) => api.get(`/organizations/${id}/`, { signal }), enabled: Boolean(id), ...options });
}
export function useRooms(filters = {}, options = {}) {
  return useQuery({ queryKey: ["rental-rooms", filters], queryFn: () => api.get(`/properties/rooms/${toSearchParams(filters)}`), enabled: Boolean(filters.property), ...options });
}
export function useMonthlyCharges(lease, page = 1, { activeOn, ...options } = {}) {
  const date = new Date();
  const month = activeOn || `${date.getFullYear()}-${String(date.getMonth() + 1).padStart(2, "0")}-01`;
  return useQuery({ queryKey: ["monthly-charges", lease, page, month], queryFn: async () => {
    const [list, current] = await Promise.all([
      api.get(`/billing/monthly-charges/${toSearchParams({ lease, page, page_size: 20, ordering: "-start_month,name" })}`),
      api.get(`/billing/monthly-charges/${toSearchParams({ lease, active_on: month, page_size: 50 })}`),
    ]);
    return { ...list, current: current.results };
  }, enabled: Boolean(lease), ...options });
}
function useRentalMutation(run, options = {}, keys = []) {
  const cache = useQueryClient();
  return useMutation({ mutationFn: run, retry: false, ...options, onSuccess: async (...args) => {
    if (args[0]?.created !== false) await Promise.all(keys.map((key) => cache.invalidateQueries({ queryKey: [key] })));
    await options.onSuccess?.(...args);
  } });
}
export function useSaveRentalWorkspace(id, options) { return useRentalMutation((payload) => api.patch(`/organizations/${id}/`, payload), options, ["organizations", "properties", "tenants", "leases", "portal", "settings"]); }
export function useSaveRoom(options) { return useRentalMutation(({ id, payload }) => id ? api.patch(`/properties/rooms/${id}/`, payload) : api.post("/properties/rooms/", payload), options, ["rental-rooms", "properties"]); }
export function useDeleteRoom(options) { return useRentalMutation((id) => api.delete(`/properties/rooms/${id}/`), options, ["rental-rooms", "properties"]); }
export function useAddBeds(options) { return useRentalMutation(({ room, ...payload }) => api.post(`/properties/rooms/${room}/add-beds/`, payload), options, ["rental-rooms", "properties", "subscriptions", "organizations", "reports"]); }
export function useSaveMonthlyCharge(options) { return useRentalMutation(({ id, payload }) => id ? api.patch(`/billing/monthly-charges/${id}/`, payload) : api.post("/billing/monthly-charges/", payload), options, ["monthly-charges", "leases", "billing", "portal", "documents"]); }
export function useDeleteMonthlyCharge(options) { return useRentalMutation((id) => api.delete(`/billing/monthly-charges/${id}/`), options, ["monthly-charges", "leases", "billing", "portal", "documents"]); }
