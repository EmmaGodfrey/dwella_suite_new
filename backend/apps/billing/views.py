import uuid
from datetime import timedelta
from decimal import Decimal

from django.db import transaction
from django.db.models import Count, Exists, F, OuterRef, Q, Sum
from django.db.models.functions import Coalesce, TruncMonth
from django.utils import timezone
from django_filters import rest_framework as filters
from rest_framework.decorators import action
from rest_framework.exceptions import PermissionDenied, ValidationError
from rest_framework.parsers import MultiPartParser
from rest_framework.response import Response

from apps.audit.services import record_event
from apps.common.property_scope import touch
from apps.common.viewsets import OrganizationScopedModelViewSet
from apps.integrations import smart_invoice
from apps.leases.models import Lease
from apps.tenants.models import Tenant

from . import bulk_history, checklist
from .history import plan_history, read_history_file, record_tenant_history
from .models import Invoice, Payment, PaymentInstruction
from .serializers import (
    BulkHistorySerializer,
    GenerateInvoicesSerializer,
    InvoiceDetailSerializer,
    InvoiceSerializer,
    MonthChecklistSerializer,
    PaymentInstructionSerializer,
    PaymentPlanSerializer,
    PaymentSerializer,
    ReceiptSerializer,
    RecordHistorySerializer,
    RecordPaymentSerializer,
    RecordTenantPaymentSerializer,
    ReversePaymentSerializer,
    month_value,
)
from .services import (
    apply_late_fees,
    first_of_month,
    generate_rent_invoices,
    month_bounds,
    payment_plan,
    record_payment,
    record_tenant_payment,
    reverse_payment,
    void_invoice,
)

ZERO = Decimal("0")


def money(value):
    """Format like the serializers' DecimalFields: a 2-place string."""
    return str(Decimal(value).quantize(Decimal("0.01")))


class InvoiceFilter(filters.FilterSet):
    tenant = filters.UUIDFilter(field_name="tenant__public_id")
    lease = filters.UUIDFilter(field_name="lease__public_id")
    property = filters.UUIDFilter(field_name="unit__property__public_id")
    overdue = filters.BooleanFilter(method="filter_overdue")
    unpaid = filters.BooleanFilter(method="filter_unpaid")

    class Meta:
        model = Invoice
        fields = ["status", "tenant", "lease", "property", "period_start", "overdue", "unpaid"]

    def filter_overdue(self, queryset, name, value):
        overdue = Q(status__in=Invoice.UNPAID_STATUSES, due_date__lt=timezone.localdate())
        return queryset.filter(overdue) if value else queryset.exclude(overdue)

    def filter_unpaid(self, queryset, name, value):
        unpaid = Q(status__in=Invoice.UNPAID_STATUSES)
        return queryset.filter(unpaid) if value else queryset.exclude(unpaid)


class InvoiceViewSet(OrganizationScopedModelViewSet):
    queryset = Invoice.objects.select_related(
        "tenant", "lease", "unit__property", "charged_for"
    ).prefetch_related("lines", "fiscal_receipts")
    filterset_class = InvoiceFilter
    search_fields = ["reference", "tenant__full_name", "tenant__phone_number", "unit__name"]
    ordering_fields = ["due_date", "issue_date", "total", "reference"]
    # Invoices are financial records: corrected by voiding, never deleted.
    http_method_names = ["get", "post", "patch", "head", "options"]

    def get_serializer_class(self):
        if self.action == "retrieve":
            return InvoiceDetailSerializer
        return InvoiceSerializer

    def get_queryset(self):
        from apps.payments.models import Collection

        # One flat flag, no per-row query: money for this invoice is already on its way.
        queryset = (
            super()
            .get_queryset()
            .annotate(
                payment_pending=Exists(
                    Collection.objects.filter(invoice=OuterRef("pk"), status="pending")
                )
            )
        )
        if self.action == "retrieve":
            queryset = queryset.select_related("organization__smart_invoice").prefetch_related(
                "payments__recorded_by",
                "payments__collection__destination",
                "payments__collection__payout",
            )
        return queryset

    def detail_response(self, invoice, status=200):
        invoice = self.get_queryset().get(pk=invoice.pk)
        return Response(
            InvoiceDetailSerializer(invoice, context=self.get_serializer_context()).data,
            status=status,
        )

    @action(detail=True, methods=["post"])
    def document(self, request, public_id=None):
        from apps.documents.serializers import DocumentSerializer
        from apps.documents.services import create_invoice_document
        from apps.documents.throttles import DocumentWriteThrottle

        throttle = DocumentWriteThrottle()
        if not throttle.allow_request(request, self):
            self.throttled(request, throttle.wait())
        document = create_invoice_document(request, self.get_object())
        return Response(DocumentSerializer(document, context={"request": request}).data)

    @action(detail=True, methods=["post"], url_path="record-payment")
    def record_payment(self, request, public_id=None):
        invoice = self.get_object()
        serializer = RecordPaymentSerializer(data=request.data)
        serializer.is_valid(raise_exception=True)
        data = serializer.validated_data
        payment = record_payment(
            invoice=invoice,
            amount=data["amount"],
            method=data["method"],
            paid_on=data.get("paid_on") or timezone.localdate(),
            reference=data["reference"].strip(),
            notes=data["notes"].strip(),
            recorded_by=request.user,
        )
        self.action = "retrieve"
        response = self.detail_response(invoice, status=201)
        response.data["recorded_payment"] = PaymentSerializer(
            payment, context=self.get_serializer_context()
        ).data
        return response

    @action(detail=True, methods=["post"])
    def void(self, request, public_id=None):
        invoice = void_invoice(self.get_object())
        self.action = "retrieve"
        return self.detail_response(invoice)

    @action(detail=True, methods=["post"], url_path="send-to-zra")
    def send_to_zra(self, request, public_id=None):
        """Send (or resend) this invoice to ZRA Smart Invoice."""
        invoice = self.get_object()
        if not smart_invoice.ready_settings(invoice.organization):
            raise ValidationError({"fiscal_status": ["Turn on ZRA Smart Invoice first."]})
        receipts = invoice.fiscal_receipts.all()
        if not receipts.exists():
            if invoice.status == Invoice.Status.VOID:
                raise ValidationError({"fiscal_status": ["This invoice is void."]})
            with transaction.atomic():
                if smart_invoice.queue_sale_receipt(invoice) is None:
                    raise ValidationError({"fiscal_status": ["Deposits are not reported to ZRA."]})
        smart_invoice.resend_receipts(receipts)
        self.action = "retrieve"
        return self.detail_response(invoice)

    @action(detail=False, methods=["post"])
    def generate(self, request):
        serializer = GenerateInvoicesSerializer(data=request.data)
        serializer.is_valid(raise_exception=True)
        period = serializer.validated_data["period"]
        organization = self.get_organization()
        scope = self.get_property_scope()
        # The properties actually billed, so work done under a cover is audited.
        touched = set()
        created, skipped = generate_rent_invoices(
            organization, period, scope=scope, touched=touched
        )
        late_fees = apply_late_fees(organization, scope=scope, touched=touched)
        touch(request, *touched)
        return Response(
            {
                "period": period.isoformat(),
                "created": created,
                "already_billed": skipped,
                "late_fees_added": late_fees,
            }
        )

    @action(detail=False, methods=["get"])
    def summary(self, request):
        today = timezone.localdate()
        first, last = month_bounds(first_of_month(today))
        invoices = self.get_queryset().exclude(status=Invoice.Status.VOID)
        unpaid = invoices.filter(status__in=Invoice.UNPAID_STATUSES)
        overdue = unpaid.filter(due_date__lt=today)
        outstanding = F("total") - F("amount_paid")
        # Old debt brought into Dwella counts as owed, but was not billed this month.
        charges = invoices.filter(is_opening_balance=False)
        payments = Payment.objects.filter(invoice__in=self.get_queryset(), reversed_at__isnull=True)
        collected = payments.filter(paid_on__range=(first, last)).aggregate(
            total=Coalesce(Sum("amount"), ZERO)
        )
        # Rent counts toward the month it is for, so a late invoice run still
        # lands in the right month; one-off charges fall back to issue date.
        by_period = charges.annotate(month=TruncMonth(Coalesce("period_start", "issue_date")))
        # This month's invoices split three ways so the parts add up to what
        # was billed: already paid, still within terms, and past due.
        this_month = by_period.filter(month=first).aggregate(
            billed=Coalesce(Sum("total"), ZERO),
            paid=Coalesce(Sum("amount_paid"), ZERO),
            not_yet_due=Coalesce(Sum(outstanding, filter=Q(due_date__gte=today)), ZERO),
            overdue=Coalesce(Sum(outstanding, filter=Q(due_date__lt=today)), ZERO),
            count=Count("id"),
        )
        invoices_this_month = this_month.pop("count")
        # Six months of billed vs collected, keyed by the month billed for.
        months = [first]
        for _ in range(5):
            months.insert(0, first_of_month(months[0] - timedelta(days=1)))
        by_month = {
            row["month"]: row
            for row in by_period.filter(month__gte=months[0])
            .values("month")
            .annotate(billed=Sum("total"), collected=Sum("amount_paid"))
        }
        return Response(
            {
                "month": first.isoformat(),
                # Billed uses the same month-billed-for basis as the dashboard
                # breakdown, so both screens report one figure.
                "billed_this_month": money(this_month["billed"]),
                "invoices_this_month": invoices_this_month,
                # Cash recorded this month against any invoice, old or new.
                "collected_this_month": money(collected["total"]),
                "outstanding": money(
                    unpaid.aggregate(total=Coalesce(Sum(outstanding), ZERO))["total"]
                ),
                "overdue": money(
                    overdue.aggregate(total=Coalesce(Sum(outstanding), ZERO))["total"]
                ),
                "overdue_count": overdue.count(),
                "month_breakdown": {key: money(value) for key, value in this_month.items()},
                "history": [
                    {
                        "month": month.isoformat(),
                        "billed": money(by_month.get(month, {}).get("billed") or ZERO),
                        "collected": money(by_month.get(month, {}).get("collected") or ZERO),
                    }
                    for month in months
                ],
            }
        )


class PaymentFilter(filters.FilterSet):
    tenant = filters.UUIDFilter(field_name="tenant__public_id")
    invoice = filters.UUIDFilter(field_name="invoice__public_id")
    reversed = filters.BooleanFilter(method="filter_reversed")

    def filter_reversed(self, queryset, name, value):
        return queryset.filter(reversed_at__isnull=not value)

    class Meta:
        model = Payment
        fields = ["tenant", "invoice", "method", "reversed"]


class PaymentViewSet(OrganizationScopedModelViewSet):
    serializer_class = PaymentSerializer
    queryset = Payment.objects.select_related(
        "invoice__unit__property",
        "tenant",
        "recorded_by",
        "organization",
        "reversed_by",
        "collection__invoice",
        "collection__payment",
        "collection__destination",
        "collection__payout",
    )
    filterset_class = PaymentFilter
    search_fields = ["receipt_number", "reference", "tenant__full_name"]
    ordering_fields = ["paid_on", "amount", "created_at"]
    # Payments are created through an invoice's record-payment action, or `record`.
    http_method_names = ["get", "post", "head", "options"]

    def get_serializer_class(self):
        return ReceiptSerializer if self.action in ("retrieve", "reverse") else PaymentSerializer

    def create(self, request, *args, **kwargs):
        from rest_framework.exceptions import MethodNotAllowed

        raise MethodNotAllowed("POST", detail="Record payments against an invoice.")

    def tenant_work(self, tenant_public_id):
        """The tenant, their invoices and their leases, limited to what this person may
        work on. 404 when there is nothing of theirs to act on."""
        from rest_framework.exceptions import NotFound

        organization = self.get_organization()
        scope = self.get_property_scope()
        invoices = scope.filter(
            Invoice.objects.for_organization(organization).filter(
                tenant__public_id=tenant_public_id
            )
        )
        leases = scope.filter(
            Lease.objects.for_organization(organization).filter(tenant__public_id=tenant_public_id)
        )
        tenant = Tenant.objects.filter(
            organization=organization, public_id=tenant_public_id
        ).first()
        if tenant is None or not (invoices.exists() or leases.exists()):
            raise NotFound("No invoices found for this tenant.")
        return tenant, invoices, leases

    @action(detail=False, methods=["post"], url_path="plan")
    def plan(self, request):
        """Where an amount would go for a tenant, over all their open invoices."""
        serializer = PaymentPlanSerializer(data=request.data)
        serializer.is_valid(raise_exception=True)
        data = serializer.validated_data
        _, invoices, leases = self.tenant_work(data["tenant"])
        result = payment_plan(invoices, data["amount"])
        advance = {}
        if result["surplus"] > 0:
            from .services import advance_review, advance_schedule, open_invoices

            owed_leases = set(
                open_invoices(invoices).exclude(lease_id=None).values_list("lease_id", flat=True)
            )
            active = leases.filter(status=Lease.Status.ACTIVE)
            if len(owed_leases) == 1:
                active = active.filter(pk__in=owed_leases)
            candidates = list(active.select_related("organization", "tenant")[:2])
            chosen = next((lease for lease in candidates if owed_leases == {lease.pk}), None)
            if not owed_leases and len(candidates) == 1:
                chosen = candidates[0]
            if chosen:
                try:
                    schedule = advance_schedule(chosen, result["surplus"], timezone.localdate())
                    advance = {
                        "advance_review": advance_review(chosen, schedule),
                        "advance_rows": [
                            {
                                **{
                                    key: row[key]
                                    for key in ("month", "total", "applied", "balance_after")
                                },
                                "lines": [
                                    {key: line[key] for key in ("kind", "description", "amount")}
                                    for line in row["lines"]
                                ],
                            }
                            for row in schedule
                        ],
                    }
                except ValidationError as error:
                    advance = {"advance_error": str(error.detail)}
            else:
                advance = {"advance_error": "There is no single active lease to bill ahead for."}
        return Response(
            {
                **advance,
                "owed": result["owed"],
                "surplus": result["surplus"],
                "held": result["held"],
                "rows": [
                    {
                        "id": str(invoice.public_id),
                        "reference": invoice.reference,
                        "period_start": invoice.period_start,
                        "due_date": invoice.due_date,
                        "balance": invoice.balance,
                        "applied": part,
                        "balance_after": invoice.balance - part,
                    }
                    for invoice, part in result["rows"]
                ],
            }
        )

    @action(detail=False, methods=["post"], url_path="record")
    def record(self, request):
        """Record one payment for a tenant across their open invoices, oldest first."""
        serializer = RecordTenantPaymentSerializer(data=request.data)
        serializer.is_valid(raise_exception=True)
        data = serializer.validated_data
        # Only invoices this person may work on (their properties) are ever touched.
        tenant, invoices, leases = self.tenant_work(data["tenant"])
        # A first advance payment has no invoice yet, but the tenant still needs a lease
        # here; tenant_work has already refused when there is neither.
        if not invoices.exists() and not data["advance"]:
            from rest_framework.exceptions import NotFound

            raise NotFound("No invoices found for this tenant.")
        if "invoices" in data:
            invoices = invoices.filter(public_id__in=data["invoices"])
        payments, replayed = record_tenant_payment(
            tenant=tenant,
            invoices=invoices,
            amount=data["amount"],
            method=data["method"],
            paid_on=data.get("paid_on") or timezone.localdate(),
            operation_id=data["operation_id"],
            reference=data["reference"].strip(),
            notes=data["notes"].strip(),
            recorded_by=request.user,
            advance=data["advance"],
            advance_review=data.get("advance_review"),
            leases=leases,
            selection=data.get("invoices"),
        )
        by_pk = {row.pk: row for row in self.get_queryset().filter(pk__in=[p.pk for p in payments])}
        if replayed and len(by_pk) != len(payments):
            # Some of the original receipts are in properties this person no longer works
            # on. Show none of it rather than part, and record nothing new.
            raise PermissionDenied(
                "This payment was recorded earlier, and part of it is outside your properties."
            )
        rows = [by_pk[payment.pk] for payment in payments]
        return Response(
            PaymentSerializer(rows, many=True, context=self.get_serializer_context()).data,
            # A repeat of an attempt that went through says so, and changes nothing.
            status=200 if replayed else 201,
        )

    @action(detail=False, methods=["post"], url_path="history/preview")
    def history_preview(self, request):
        """What each month of a catch-up table would do. Writes nothing."""
        serializer = RecordHistorySerializer(data=request.data)
        serializer.is_valid(raise_exception=True)
        data = serializer.validated_data
        tenant, invoices, leases = self.tenant_work(data["tenant"])
        plan = plan_history(tenant=tenant, rows=data["rows"], leases=leases, invoices=invoices)
        from .history import history_review

        return Response(
            {
                "review": history_review(data["rows"], plan),
                "rows": [
                    {"error": item["error"]}
                    if "error" in item
                    else {
                        "ok": True,
                        "lease": item["lease"].reference,
                        "invoice": item["invoice"].reference if item["invoice"] else None,
                        "will_create_invoice": item["invoice"] is None,
                        "balance": item["balance"],
                    }
                    for item in plan
                ],
            }
        )

    @action(detail=False, methods=["post"], url_path="history")
    def history(self, request):
        """Record a tenant's past months, each with its own amount and date; all or none."""
        serializer = RecordHistorySerializer(data=request.data)
        serializer.is_valid(raise_exception=True)
        data = serializer.validated_data
        if "operation_id" not in data:
            raise ValidationError({"operation_id": ["This field is required."]})
        tenant, invoices, leases = self.tenant_work(data["tenant"])
        payments, replayed = record_tenant_history(
            tenant=tenant,
            rows=[
                {**row, "reference": row["reference"].strip(), "notes": row["notes"].strip()}
                for row in data["rows"]
            ],
            leases=leases,
            invoices=invoices,
            operation_id=data["operation_id"],
            review=data.get("review"),
            recorded_by=request.user,
        )
        by_pk = {row.pk: row for row in self.get_queryset().filter(pk__in=[p.pk for p in payments])}
        if replayed and len(by_pk) != len(payments):
            raise PermissionDenied(
                "This was recorded earlier, and part of it is outside your properties."
            )
        rows = [by_pk[payment.pk] for payment in payments]
        return Response(
            PaymentSerializer(rows, many=True, context=self.get_serializer_context()).data,
            status=200 if replayed else 201,
        )

    def checklist_scope(self, property_public_id):
        """The property (404 unless this person works on it) and the scoped leases and
        invoices the checklist may read and write."""
        from rest_framework.exceptions import NotFound

        from apps.properties.models import Property

        organization = self.get_organization()
        scope = self.get_property_scope()
        prop = (
            scope.filter(Property.objects.for_organization(organization))
            .filter(public_id=property_public_id)
            .only("pk", "public_id", "name")
            .first()
        )
        if prop is None:
            raise NotFound("Property not found.")
        leases = scope.filter(Lease.objects.for_organization(organization))
        invoices = scope.filter(Invoice.objects.for_organization(organization))
        return organization, prop, leases, invoices

    @action(detail=False, methods=["get"], url_path="month")
    def month_sheet(self, request):
        """Every tenancy of one property for one month: what is paid and what is owed."""
        try:
            month = month_value(request.query_params.get("month", ""))
        except ValidationError as error:
            raise ValidationError({"month": error.detail}) from error
        checklist.check_month(month)
        try:
            property_id = uuid.UUID(str(request.query_params.get("property", "")))
        except ValueError as error:
            raise ValidationError({"property": ["Choose a property."]}) from error
        _, prop, leases, invoices = self.checklist_scope(property_id)
        book = checklist.load_book(leases, invoices, prop.pk, month)
        return Response(
            {"property": str(prop.public_id), "month": month, "rows": checklist.describe(book)}
        )

    def _checklist_payload(self, results, errors, review):
        return {
            "ok": not errors,
            "errors": errors,
            "review": review,
            "rows": [
                {
                    "row": r["row"],
                    "label": r["label"],
                    "amount": r["amount"],
                    "allocations": [
                        {
                            "month": a["month"],
                            "invoice": a["target"].reference if a["kind"] == "invoice" else None,
                            "new_invoice": a["kind"] == "new",
                            "applied": a["applied"],
                            "balance_after": a["balance_after"],
                            "sends_receipt": a["notify"],
                        }
                        for a in r["allocations"]
                    ],
                }
                for r in results
            ],
            "new_invoices": [
                {
                    "tenancy": r["label"],
                    "month": a["month"],
                    "rent": a["target"].monthly_rent,
                    "total": a["applied"] + a["balance_after"],
                }
                for r in results
                for a in r["allocations"]
                if a["kind"] == "new"
            ],
            "receipts": sum(len(r["allocations"]) for r in results),
            "receipts_to_send": sum(a["notify"] for r in results for a in r["allocations"]),
            "total": sum((r["amount"] for r in results), Decimal("0")),
        }

    @action(detail=False, methods=["post"], url_path="month/preview")
    def month_preview(self, request):
        """What recording the ticked rows would do. Writes nothing."""
        serializer = MonthChecklistSerializer(data=request.data)
        serializer.is_valid(raise_exception=True)
        data = serializer.validated_data
        _, prop, leases, invoices = self.checklist_scope(data["property"])
        results, errors, review = checklist.preview(
            leases=leases,
            invoices=invoices,
            property_id=prop.pk,
            month=data["month"],
            rows=data["rows"],
            send_receipts=data["send_receipts"],
        )
        return Response(self._checklist_payload(results, errors, review))

    @action(detail=False, methods=["post"], url_path="month/record")
    def month_record(self, request):
        """Record the reviewed rows, all or nothing."""
        serializer = MonthChecklistSerializer(data=request.data)
        serializer.is_valid(raise_exception=True)
        data = serializer.validated_data
        missing = [name for name in ("operation_id", "review") if name not in data]
        if missing:
            raise ValidationError({name: ["This field is required."] for name in missing})
        organization, prop, leases, invoices = self.checklist_scope(data["property"])
        payments, replayed = checklist.record_month(
            organization=organization,
            leases=leases,
            invoices=invoices,
            property_id=prop.pk,
            month=data["month"],
            rows=data["rows"],
            send_receipts=data["send_receipts"],
            review=data["review"],
            operation_id=data["operation_id"],
            recorded_by=request.user,
        )
        by_pk = {row.pk: row for row in self.get_queryset().filter(pk__in=[p.pk for p in payments])}
        if replayed and len(by_pk) != len(payments):
            raise PermissionDenied(
                "This was recorded earlier, and part of it is outside your properties."
            )
        rows = [by_pk[payment.pk] for payment in payments]
        return Response(
            PaymentSerializer(rows, many=True, context=self.get_serializer_context()).data,
            status=200 if replayed else 201,
        )

    @action(
        detail=False,
        methods=["post"],
        url_path="history/file",
        parser_classes=[MultiPartParser],
    )
    def history_file(self, request):
        """Read a CSV or Excel file into rows for the table. Records nothing."""
        upload = request.FILES.get("file")
        if upload is None:
            raise ValidationError({"file": ["Choose a CSV or XLSX file."]})
        return Response({"rows": read_history_file(upload)})

    def bulk_history_scope(self):
        organization = self.get_organization()
        scope = self.get_property_scope()
        return (
            organization,
            scope.filter(Tenant.objects.for_organization(organization)),
            scope.filter(Lease.objects.for_organization(organization)),
            scope.filter(Invoice.objects.for_organization(organization)),
        )

    @action(detail=False, methods=["post"], url_path="history/bulk/preview")
    def bulk_history_preview(self, request):
        serializer = BulkHistorySerializer(data=request.data)
        serializer.is_valid(raise_exception=True)
        rows = serializer.validated_data["rows"]
        _, tenants, leases, invoices = self.bulk_history_scope()
        book = bulk_history.load_book(tenants=tenants, leases=leases, invoices=invoices, rows=rows)
        return Response(bulk_history.describe(rows, bulk_history.plan(rows, book)))

    @action(detail=False, methods=["post"], url_path="history/bulk/record")
    def bulk_history_record(self, request):
        serializer = BulkHistorySerializer(data=request.data)
        serializer.is_valid(raise_exception=True)
        data = serializer.validated_data
        missing = [name for name in ("operation_id", "review") if name not in data]
        if missing:
            raise ValidationError({name: ["This field is required."] for name in missing})
        organization, tenants, leases, invoices = self.bulk_history_scope()
        payments, replayed = bulk_history.record(
            organization=organization,
            tenants=tenants,
            leases=leases,
            invoices=invoices,
            rows=data["rows"],
            review=data["review"],
            operation_id=data["operation_id"],
            recorded_by=request.user,
        )
        by_pk = {p.pk: p for p in self.get_queryset().filter(pk__in=[p.pk for p in payments])}
        if len(by_pk) != len(payments):
            raise PermissionDenied("Part of this batch is outside your properties.")
        return Response(
            PaymentSerializer(
                [by_pk[p.pk] for p in payments], many=True, context=self.get_serializer_context()
            ).data,
            status=200 if replayed else 201,
        )

    @action(
        detail=False,
        methods=["post"],
        url_path="history/bulk/file",
        parser_classes=[MultiPartParser],
    )
    def bulk_history_file(self, request):
        upload = request.FILES.get("file")
        if upload is None:
            raise ValidationError({"file": ["Choose a CSV or XLSX file."]})
        return Response({"rows": read_history_file(upload, bulk=True)})

    @action(detail=True, methods=["post"])
    def reverse(self, request, public_id=None):
        serializer = ReversePaymentSerializer(data=request.data)
        serializer.is_valid(raise_exception=True)
        payment = reverse_payment(
            self.get_object(), reason=serializer.validated_data["reason"], user=request.user
        )
        payment = self.get_queryset().get(pk=payment.pk)
        return Response(self.get_serializer(payment).data)


class PaymentInstructionViewSet(OrganizationScopedModelViewSet):
    """Up to three ways tenants can pay the workspace directly, printed on invoices."""

    queryset = PaymentInstruction.objects.all()
    # The team reads these to tell tenants how to pay; where rent goes is an
    # admin decision.
    property_scoped = False
    admin_only_actions = frozenset({"create", "update", "partial_update", "destroy"})
    serializer_class = PaymentInstructionSerializer
    pagination_class = None
    http_method_names = ["get", "post", "patch", "delete", "head", "options"]

    @transaction.atomic
    def perform_create(self, serializer):
        organization = self.get_organization()
        # Lock the workspace row so two quick saves cannot pass the limit together.
        type(organization).objects.select_for_update().get(pk=organization.pk)
        if (
            PaymentInstruction.objects.filter(organization=organization).count()
            >= PaymentInstruction.MAX_PER_WORKSPACE
        ):
            raise ValidationError(
                {"detail": "You can add up to three ways to pay. Remove one first."}
            )
        instruction = serializer.save(organization=organization)
        self.audit("billing.payment_instruction_added", instruction)

    def perform_update(self, serializer):
        self.audit("billing.payment_instruction_changed", serializer.save())

    def perform_destroy(self, instance):
        self.audit("billing.payment_instruction_removed", instance)
        instance.delete()

    def audit(self, action, instruction):
        # Changed payment details are a classic fraud route: always keep a record.
        record_event(
            self.request,
            action,
            instruction,
            instruction.organization,
            kind=instruction.kind,
        )
