import { useMutation, useQuery } from "@tanstack/react-query";

import { api, apiRequest } from "./apiClient";
import { queryClient } from "./queryClient";
import { queryKeys } from "./queryKeys";

export const useDevicesQuery = () =>
  useQuery({ queryKey: queryKeys.devices, queryFn: () => apiRequest("/accounts/sessions/") });

export const useDeletionQuery = () =>
  useQuery({ queryKey: queryKeys.accountDeletion, queryFn: () => apiRequest("/accounts/deletion/") });

const useRefreshing = (mutationFn, queryKey) =>
  useMutation({ mutationFn, onSettled: () => queryClient.invalidateQueries({ queryKey }) });

export const useDeviceSignOut = () =>
  useRefreshing((id) => api.delete(`/accounts/sessions/${id}/`), queryKeys.devices);

export const useOtherDevicesSignOut = () =>
  useRefreshing(() => api.delete("/accounts/sessions/"), queryKeys.devices);

export const useKeepAccount = () =>
  useRefreshing(() => api.delete("/accounts/deletion/"), queryKeys.accountDeletion);

// Not refreshed here: an immediate deletion leaves nobody signed in to ask.
export const useDeleteAccount = () =>
  useMutation({ mutationFn: (payload) => api.post("/accounts/deletion/", payload) });
