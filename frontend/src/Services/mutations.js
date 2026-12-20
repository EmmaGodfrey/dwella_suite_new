import { useMutation } from "@tanstack/react-query";

import {
  confirmPasswordReset,
  disableTwoFactor,
  login,
  requestPasswordReset,
  registerAccount,
  startTwoFactorSetup,
  submitIdentityVerification,
  updateProfile,
  uploadAvatar,
  verifyTwoFactorLogin,
  verifyTwoFactorSetup,
} from "./auth";
import { api, apiRequest } from "./apiClient";
import { queryClient } from "./queryClient";
import { queryKeys } from "./queryKeys";
import { USER_STORAGE_KEY } from "../shared/storage";

export function useLoginMutation(options = {}) {
  return useMutation({
    mutationFn: login,
    onSuccess: (data, variables, context) => {
      if (data.user && data.token) {
        queryClient.setQueryData(queryKeys.currentUser, data.user);
      }
      options.onSuccess?.(data, variables, context);
    },
    onError: options.onError,
  });
}

export function useRegisterMutation(options = {}) {
  return useMutation({
    mutationFn: registerAccount,
    onSuccess: (data, variables, context) => {
      queryClient.clear();
      queryClient.setQueryData(queryKeys.currentUser, data.user);
      options.onSuccess?.(data, variables, context);
    },
    onError: options.onError,
  });
}

export function useSaveSetupMutation(options = {}) {
  return useMutation({
    mutationFn: (payload) => api.post("/organizations/onboarding/", payload),
    onSuccess: async (data, variables, context) => {
      await queryClient.invalidateQueries();
      const user = queryClient.getQueryData(queryKeys.currentUser);
      if (user) localStorage.setItem(USER_STORAGE_KEY, JSON.stringify(user));
      options.onSuccess?.(data, variables, context);
    },
    onError: options.onError,
  });
}

export function useReadNotificationsMutation(options = {}) {
  return useMutation({
    mutationFn: (ids) => api.post("/notifications/", { ids }),
    onSuccess: (data, variables, context) => {
      queryClient.invalidateQueries({ queryKey: queryKeys.notifications });
      options.onSuccess?.(data, variables, context);
    },
    onError: options.onError,
  });
}

export function useExportReportMutation() {
  return useMutation({
    mutationFn: async ({ report, property }) => {
      const params = new URLSearchParams({ export: "csv", ...(property ? { property } : {}) });
      const csv = await apiRequest(`/reports/${report}/?${params}`);
      const url = URL.createObjectURL(new Blob([csv], { type: "text/csv;charset=utf-8" }));
      const link = document.createElement("a");
      link.href = url;
      link.download = `dwella-${report}.csv`;
      document.body.append(link);
      link.click();
      link.remove();
      setTimeout(() => URL.revokeObjectURL(url), 1000);
    },
  });
}

export function useTwoFactorLoginMutation(options = {}) {
  return useMutation({
    mutationFn: verifyTwoFactorLogin,
    onSuccess: (data, variables, context) => {
      queryClient.setQueryData(queryKeys.currentUser, data.user);
      options.onSuccess?.(data, variables, context);
    },
    onError: options.onError,
  });
}

export function usePasswordResetRequestMutation(options = {}) {
  return useMutation({
    mutationFn: requestPasswordReset,
    onSuccess: options.onSuccess,
    onError: options.onError,
  });
}

export function usePasswordResetConfirmMutation(options = {}) {
  return useMutation({
    mutationFn: confirmPasswordReset,
    onSuccess: options.onSuccess,
    onError: options.onError,
  });
}

export function useTwoFactorSetupMutation(options = {}) {
  return useMutation({
    gcTime: 0,
    mutationFn: startTwoFactorSetup,
    onSuccess: options.onSuccess,
    onError: options.onError,
  });
}

export function useTwoFactorSetupVerifyMutation(options = {}) {
  return useMutation({
    mutationFn: verifyTwoFactorSetup,
    onSuccess: (data, variables, context) => {
      queryClient.invalidateQueries({ queryKey: queryKeys.currentUser });
      options.onSuccess?.(data, variables, context);
    },
    onError: options.onError,
  });
}

export function useTwoFactorDisableMutation(options = {}) {
  return useMutation({
    mutationFn: disableTwoFactor,
    onSuccess: (data, variables, context) => {
      queryClient.invalidateQueries({ queryKey: queryKeys.currentUser });
      options.onSuccess?.(data, variables, context);
    },
    onError: options.onError,
  });
}

export function useProfileUpdateMutation(options = {}) {
  return useMutation({
    mutationFn: updateProfile,
    onSuccess: (data, variables, context) => {
      queryClient.setQueryData(queryKeys.currentUser, data);
      options.onSuccess?.(data, variables, context);
    },
    onError: options.onError,
  });
}

export function useAvatarUploadMutation(options = {}) {
  return useMutation({
    mutationFn: uploadAvatar,
    onSuccess: (data, variables, context) => {
      queryClient.setQueryData(queryKeys.currentUser, data);
      options.onSuccess?.(data, variables, context);
    },
    onError: options.onError,
  });
}

export function useIdentityVerificationMutation(options = {}) {
  return useMutation({
    mutationFn: submitIdentityVerification,
    onSuccess: (data, variables, context) => {
      queryClient.setQueryData(queryKeys.currentUser, data);
      options.onSuccess?.(data, variables, context);
    },
    onError: options.onError,
  });
}

export function useSavePropertyMutation(options = {}) {
  return useMutation({
    mutationKey: ["saveProperty"],
    mutationFn: ({ id, payload }) => id ? api.patch(`/properties/${id}/`, payload) : api.post("/properties/", payload),
    onSuccess: (data, variables, context) => {
      queryClient.invalidateQueries({ queryKey: ["properties"] });
      queryClient.invalidateQueries({ queryKey: ["tenants"] });
      queryClient.invalidateQueries({ queryKey: ["portal"] });
      queryClient.invalidateQueries({ queryKey: queryKeys.dashboardSummary });
      queryClient.invalidateQueries({ queryKey: queryKeys.onboarding });
      queryClient.invalidateQueries({ queryKey: ["reports"] });
      queryClient.invalidateQueries({ queryKey: ["billing"] });
      queryClient.invalidateQueries({ queryKey: queryKeys.notifications });
      options.onSuccess?.(data, variables, context);
    },
    onError: options.onError,
  });
}

export function useSaveUnitMutation(options = {}) {
  return useMutation({
    mutationKey: ["saveUnit"],
    mutationFn: ({ id, payload }) => id
      ? api.patch(`/properties/units/${id}/`, payload)
      : api.post("/properties/units/", payload),
    onSuccess: (data, variables, context) => {
      queryClient.invalidateQueries({ queryKey: ["properties"] });
      queryClient.invalidateQueries({ queryKey: queryKeys.dashboardSummary });
      queryClient.invalidateQueries({ queryKey: queryKeys.onboarding });
      queryClient.invalidateQueries({ queryKey: ["reports"] });
      queryClient.invalidateQueries({ queryKey: ["billing"] });
      queryClient.invalidateQueries({ queryKey: queryKeys.notifications });
      options.onSuccess?.(data, variables, context);
    },
    onError: options.onError,
  });
}

// Archive, restore or delete a property or unit. Delete is refused (409) when it has history.
export function useLifecycleMutation(kind, options = {}) {
  const base = kind === "unit" ? "/properties/units" : "/properties";
  return useMutation({
    mutationKey: ["lifecycle", kind],
    mutationFn: ({ id, action }) => action === "delete"
      ? api.delete(`${base}/${id}/`)
      : api.post(`${base}/${id}/${action}/`, {}),
    onSuccess: (data, variables, context) => {
      const deleted = variables.action === "delete";
      if (deleted && kind === "property") queryClient.setQueryData(queryKeys.property(variables.id), null);
      queryClient.invalidateQueries({
        queryKey: ["properties"],
        // Lists must refresh, but a deleted detail or its connections cannot be fetched.
        predicate: ({ queryKey: key }) => !deleted || !(
          (kind === "property" && key[1] === "detail" && key[2] === variables.id) ||
          (key[1] === "connections" && key[2] === kind && key[3] === variables.id)
        ),
      });
      queryClient.invalidateQueries({ queryKey: queryKeys.dashboardSummary });
      queryClient.invalidateQueries({ queryKey: queryKeys.onboarding });
      queryClient.invalidateQueries({ queryKey: ["reports"] });
      queryClient.invalidateQueries({ queryKey: ["billing"] });
      queryClient.invalidateQueries({ queryKey: ["leases"] });
      options.onSuccess?.(data, variables, context);
    },
    onError: options.onError,
  });
}

// A lease touches the unit's occupancy and the tenant's status, so every lease
// or tenant write refreshes all three lists plus the dashboard figures.
const invalidateTenancy = () => {
  queryClient.invalidateQueries({ queryKey: queryKeys.onboarding });
  queryClient.invalidateQueries({ queryKey: ["reports"] });
  queryClient.invalidateQueries({ queryKey: ["notifications"] });
  queryClient.invalidateQueries({ queryKey: ["tenants"] });
  queryClient.invalidateQueries({ queryKey: ["leases"] });
  queryClient.invalidateQueries({ queryKey: ["properties"] });
  queryClient.invalidateQueries({ queryKey: queryKeys.dashboardSummary });
};

export function useSaveTenantMutation(options = {}) {
  return useMutation({
    mutationKey: ["saveTenant"],
    mutationFn: ({ id, payload }) => id ? api.patch(`/tenants/${id}/`, payload) : api.post("/tenants/", payload),
    onSuccess: (data, variables, context) => {
      invalidateTenancy();
      options.onSuccess?.(data, variables, context);
    },
    onError: options.onError,
  });
}

export function useSaveLeaseMutation(options = {}) {
  return useMutation({
    mutationKey: ["saveLease"],
    mutationFn: ({ id, payload }) => id ? api.patch(`/leases/${id}/`, payload) : api.post("/leases/", payload),
    onSuccess: (data, variables, context) => {
      invalidateTenancy();
      options.onSuccess?.(data, variables, context);
    },
    onError: options.onError,
  });
}

export function useLeaseActionMutation(options = {}) {
  return useMutation({
    mutationKey: ["leaseAction"],
    mutationFn: ({ id, action }) => api.post(`/leases/${id}/${action}/`),
    onSuccess: (data, variables, context) => {
      invalidateTenancy();
      options.onSuccess?.(data, variables, context);
    },
    onError: options.onError,
  });
}

export function useExtendLeaseMutation(options = {}) {
  return useMutation({
    mutationKey: ["extendLease"],
    mutationFn: ({ id, payload }) => api.post(`/leases/${id}/extend/`, payload),
    onSuccess: (data, variables, context) => {
      invalidateTenancy();
      options.onSuccess?.(data, variables, context);
    },
    onError: options.onError,
  });
}

export function useRenewLeaseMutation(options = {}) {
  return useMutation({
    mutationKey: ["renewLease"],
    mutationFn: ({ id, payload }) => api.post(`/leases/${id}/renew/`, payload),
    onSuccess: (data, variables, context) => {
      invalidateTenancy();
      options.onSuccess?.(data, variables, context);
    },
    onError: options.onError,
  });
}

// Archive, restore, or close a tenant's portal access.
export function useTenantActionMutation(options = {}) {
  return useMutation({
    mutationKey: ["tenantAction"],
    mutationFn: ({ id, action }) => api.post(`/tenants/${id}/${action}/`),
    onSuccess: (data, variables, context) => {
      invalidateTenancy();
      options.onSuccess?.(data, variables, context);
    },
    onError: options.onError,
  });
}

// Money moving changes invoices, the billing summary and tenant balances.
const invalidateBilling = () => {
  queryClient.invalidateQueries({ queryKey: queryKeys.onboarding });
  queryClient.invalidateQueries({ queryKey: ["reports"] });
  queryClient.invalidateQueries({ queryKey: ["notifications"] });
  queryClient.invalidateQueries({ queryKey: ["billing"] });
  queryClient.invalidateQueries({ queryKey: ["monthly-charges"] });
  queryClient.invalidateQueries({ queryKey: ["tenants"] });
  queryClient.invalidateQueries({ queryKey: queryKeys.dashboardSummary });
};

const billingMutation = (mutationKey, mutationFn) => (options = {}) =>
  useMutation({
    mutationKey: [mutationKey],
    mutationFn,
    onSuccess: (data, variables, context) => {
      invalidateBilling();
      options.onSuccess?.(data, variables, context);
    },
    onError: options.onError,
  });

export const useGenerateInvoicesMutation = billingMutation("generateInvoices", ({ period }) =>
  api.post("/billing/invoices/generate/", { period }),
);

export const useSaveInvoiceMutation = billingMutation("saveInvoice", ({ id, payload }) =>
  id ? api.patch(`/billing/invoices/${id}/`, payload) : api.post("/billing/invoices/", payload),
);

export const useRecordPaymentMutation = billingMutation("recordPayment", ({ id, payload }) =>
  api.post(`/billing/invoices/${id}/record-payment/`, payload),
);

export const useRecordTenantPaymentMutation = billingMutation("recordTenantPayment", (payload) =>
  api.post("/billing/payments/record/", payload),
);

export const useReversePaymentMutation = billingMutation("reversePayment", ({ id, reason }) =>
  api.post(`/billing/payments/${id}/reverse/`, { reason }),
);

export const useVoidInvoiceMutation = billingMutation("voidInvoice", ({ id }) =>
  api.post(`/billing/invoices/${id}/void/`),
);

export function useUpdateBetaApplicationMutation(options = {}) {
  return useMutation({
    mutationKey: ["updateBetaApplication"],
    mutationFn: ({ id, payload }) => api.patch(`/marketing/admin/beta-applications/${id}/`, payload),
    onSuccess: (data, variables, context) => {
      queryClient.invalidateQueries({ queryKey: ["marketing", "betaApplications"] });
      options.onSuccess?.(data, variables, context);
    },
    onError: options.onError,
  });
}

export function useCreateBetaApplicationMutation(options = {}) {
  return useMutation({
    mutationKey: ["createBetaApplication"],
    mutationFn: (payload) => api.post("/marketing/admin/beta-applications/", payload),
    onSuccess: (data, variables, context) => {
      queryClient.invalidateQueries({ queryKey: ["marketing", "betaApplications"] });
      options.onSuccess?.(data, variables, context);
    },
    onError: options.onError,
  });
}

export function useSendBetaAccessMutation(options = {}) {
  return useMutation({
    mutationKey: ["sendBetaAccess"],
    mutationFn: (id) => api.post(`/marketing/admin/beta-applications/${id}/send-access/`),
    onSuccess: (data, variables, context) => {
      queryClient.invalidateQueries({ queryKey: ["marketing", "betaApplications"] });
      options.onSuccess?.(data, variables, context);
    },
    onError: options.onError,
  });
}

// Sends one batch; the caller repeats while signups are still waiting.
export function useSendBetaAccessToAllMutation(options = {}) {
  return useMutation({
    mutationKey: ["sendBetaAccessToAll"],
    mutationFn: () => api.post("/marketing/admin/beta-applications/send-access-all/"),
    onSettled: () => queryClient.invalidateQueries({ queryKey: ["marketing", "betaApplications"] }),
    ...options,
  });
}

// A job closing can bill the tenant, so maintenance writes refresh billing too.
const maintenanceMutation = (mutationKey, mutationFn) => (options = {}) =>
  useMutation({
    mutationKey: [mutationKey],
    mutationFn,
    onSuccess: (data, variables, context) => {
      queryClient.invalidateQueries({ queryKey: ["maintenance"] });
      invalidateBilling();
      options.onSuccess?.(data, variables, context);
    },
    onError: options.onError,
  });

export const useSaveMaintenanceRequestMutation = maintenanceMutation("saveMaintenanceRequest", ({ id, payload }) =>
  id ? api.patch(`/maintenance/requests/${id}/`, payload) : api.post("/maintenance/requests/", payload),
);

// `action` is one of assign, start, complete, cancel.
export const useMaintenanceActionMutation = maintenanceMutation("maintenanceAction", ({ id, action, payload = {} }) =>
  api.post(`/maintenance/requests/${id}/${action}/`, payload),
);

export const useMaintenanceUpdateMutation = maintenanceMutation("maintenanceUpdate", ({ id, payload }) =>
  api.post(`/maintenance/requests/${id}/updates/`, payload),
);

export const useMaintenancePhotoMutation = maintenanceMutation("maintenancePhoto", ({ id, file }) => {
  const body = new FormData();
  body.append("image", file);
  return api.post(`/maintenance/requests/${id}/photos/`, body);
});

export const useSaveVendorMutation = maintenanceMutation("saveVendor", ({ id, payload }) =>
  id ? api.patch(`/maintenance/vendors/${id}/`, payload) : api.post("/maintenance/vendors/", payload),
);

export const useArchiveVendorMutation = maintenanceMutation("archiveVendor", ({ id }) =>
  api.delete(`/maintenance/vendors/${id}/`),
);
