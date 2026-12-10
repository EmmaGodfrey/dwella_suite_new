from django.urls import path

from .import_views import (
    ConfirmPropertiesImportView,
    ConfirmTenantsImportView,
    ConfirmUnitsImportView,
    PreviewPropertiesImportView,
    PreviewTenantsImportView,
    PreviewUnitsImportView,
)
from .message_views import ConfirmMessageAction, PreviewMessageAction
from .rental_views import (
    AddRoomBeds,
    CreateMonthlyCharge,
    LookupAccommodation,
    LookupMonthlyCharges,
    LookupRentalSettings,
    UpdateAccommodation,
    UpdateMonthlyCharge,
    UpdatePropertyRentalSettings,
    UpdateWorkspaceRentalSettings,
)
from .views import (
    CreateDraftLeaseView,
    CreateInvoiceView,
    CreateMaintenanceCommentView,
    CreateMaintenanceRequestView,
    CreatePropertyView,
    CreateRoomView,
    CreateTenantView,
    CreateUnitView,
    CreateVendorView,
    LookupRoomsView,
    RecordInvoicePaymentView,
)

app_name = "assistant"

urlpatterns = [
    path("tenants/accommodation/lookup/", LookupAccommodation.as_view()),
    path("rental-settings/lookup/", LookupRentalSettings.as_view()),
    path("rental-settings/", UpdateWorkspaceRentalSettings.as_view()),
    path("properties/<uuid:public_id>/rental-settings/", UpdatePropertyRentalSettings.as_view()),
    path("tenants/<uuid:public_id>/accommodation/", UpdateAccommodation.as_view()),
    path("rooms/<uuid:public_id>/add-beds/", AddRoomBeds.as_view()),
    path("monthly-charges/", CreateMonthlyCharge.as_view()),
    path("monthly-charges/lookup/", LookupMonthlyCharges.as_view()),
    path("monthly-charges/<uuid:public_id>/", UpdateMonthlyCharge.as_view()),
    path("message-previews/", PreviewMessageAction.as_view()),
    path("message-previews/<uuid:public_id>/confirm/", ConfirmMessageAction.as_view()),
    path("properties/", CreatePropertyView.as_view(), name="create-property"),
    path("units/", CreateUnitView.as_view(), name="create-unit"),
    path("rooms/", CreateRoomView.as_view(), name="create-room"),
    path("rooms/lookup/", LookupRoomsView.as_view(), name="lookup-rooms"),
    path("tenants/", CreateTenantView.as_view(), name="create-tenant"),
    path("imports/properties/preview/", PreviewPropertiesImportView.as_view()),
    path("imports/properties/confirm/", ConfirmPropertiesImportView.as_view()),
    path("imports/units/preview/", PreviewUnitsImportView.as_view()),
    path("imports/units/confirm/", ConfirmUnitsImportView.as_view()),
    path("imports/tenants/preview/", PreviewTenantsImportView.as_view()),
    path("imports/tenants/confirm/", ConfirmTenantsImportView.as_view()),
    path("draft-leases/", CreateDraftLeaseView.as_view(), name="create-draft-lease"),
    path("invoices/", CreateInvoiceView.as_view(), name="create-invoice"),
    path(
        "invoices/<uuid:public_id>/payments/",
        RecordInvoicePaymentView.as_view(),
        name="record-invoice-payment",
    ),
    path("vendors/", CreateVendorView.as_view(), name="create-vendor"),
    path(
        "maintenance-requests/",
        CreateMaintenanceRequestView.as_view(),
        name="create-maintenance-request",
    ),
    path(
        "maintenance-requests/<uuid:public_id>/comments/",
        CreateMaintenanceCommentView.as_view(),
        name="create-maintenance-comment",
    ),
]
