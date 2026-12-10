import re
from datetime import date, datetime
from decimal import Decimal

from django.utils import timezone
from rest_framework import serializers

from apps.common.serializers import OrganizationScopedSerializer
from apps.integrations.models import FiscalReceipt
from apps.integrations.serializers import FiscalReceiptSerializer
from apps.leases.models import Lease
from apps.organizations.branding import receipt_issuer
from apps.payments.serializers import CollectionSerializer
from apps.tenants.models import Tenant
from apps.tenants.phone import detect_operator, normalize_zambian_mobile

from .history import MAX_HISTORY_ROWS
from .models import Invoice, InvoiceLine, Payment, PaymentInstruction
from .receipt_fields import AllocationFields
from .services import create_invoice


def scoped(serializer, model):
    from apps.common.property_scope import scoped_for_view

    return scoped_for_view(serializer.context.get("view"), model)


class InvoiceLineSerializer(serializers.ModelSerializer):
    class Meta:
        model = InvoiceLine
        fields = ["kind", "description", "amount"]

    def validate_amount(self, value):
        if value <= 0:
            raise serializers.ValidationError("Amount must be more than zero.")
        return value


class PaymentSerializer(OrganizationScopedSerializer):
    online_payment = CollectionSerializer(source="collection", read_only=True, default=None)
    invoice_id = serializers.UUIDField(source="invoice.public_id", read_only=True)
    invoice_reference = serializers.CharField(source="invoice.reference", read_only=True)
    tenant_name = serializers.CharField(source="tenant.full_name", read_only=True)
    recorded_by_name = serializers.SerializerMethodField()

    class Meta:
        model = Payment
        fields = [
            "online_payment",
            "id",
            "organization_id",
            "receipt_number",
            "invoice_id",
            "invoice_reference",
            "tenant_name",
            "amount",
            "method",
            "paid_on",
            "reference",
            "notes",
            "recorded_by_name",
            "reversed_at",
            "reversal_reason",
            "created_at",
        ]
        read_only_fields = fields

    def get_recorded_by_name(self, obj):
        user = obj.recorded_by
        return (user.get_full_name() or user.username) if user else None


class ReceiptSerializer(AllocationFields, PaymentSerializer):
    missing_details = serializers.SerializerMethodField()

    def get_missing_details(self, obj):
        from apps.tenants.details import receipt_missing_details

        return receipt_missing_details(obj)

    issuer = serializers.SerializerMethodField()
    property_name = serializers.CharField(source="invoice.unit.property.name", default=None)
    unit_name = serializers.CharField(source="invoice.unit.name", default=None)
    tenant_phone = serializers.CharField(source="tenant.phone_number", read_only=True)
    invoice_total = serializers.DecimalField(
        source="invoice.total", max_digits=12, decimal_places=2, read_only=True
    )
    current_balance = serializers.DecimalField(
        source="invoice.balance", max_digits=12, decimal_places=2, read_only=True
    )
    reversed_by_name = serializers.SerializerMethodField()
    tenant_id = serializers.UUIDField(source="tenant.public_id", read_only=True)

    class Meta(PaymentSerializer.Meta):
        fields = [
            *PaymentSerializer.Meta.fields,
            "tenant_id",
            "issuer",
            "missing_details",
            "property_name",
            "unit_name",
            "tenant_phone",
            "invoice_total",
            "current_balance",
            "reversed_by_name",
            "allocation",
            "deposit_held",
        ]
        read_only_fields = fields

    def get_issuer(self, obj):
        return receipt_issuer(obj.organization, self.context.setdefault("issuer_cache", {}))

    def get_reversed_by_name(self, obj):
        user = obj.reversed_by
        return (user.get_full_name() or user.username) if user else None


class ReversePaymentSerializer(serializers.Serializer):
    reason = serializers.CharField(max_length=500, min_length=5)


class InvoiceSerializer(OrganizationScopedSerializer):
    tenant = serializers.SlugRelatedField(slug_field="public_id", queryset=Tenant.objects.none())
    lease = serializers.SlugRelatedField(
        slug_field="public_id",
        queryset=Lease.objects.none(),
        required=False,
        allow_null=True,
        # DRF's conditional uniqueness validation must retain optional one-off invoices.
        default=None,
    )
    tenant_name = serializers.CharField(source="tenant.full_name", read_only=True)
    tenant_phone = serializers.CharField(source="tenant.phone_number", read_only=True)
    lease_reference = serializers.CharField(source="lease.reference", read_only=True, default=None)
    unit_name = serializers.CharField(source="unit.name", read_only=True, default=None)
    property_name = serializers.CharField(source="unit.property.name", read_only=True, default=None)
    balance = serializers.DecimalField(max_digits=12, decimal_places=2, read_only=True)
    days_overdue = serializers.SerializerMethodField()
    # An online payment is in flight (set by the invoice list); hand payments wait for it.
    payment_pending = serializers.BooleanField(read_only=True, default=False)
    fiscal_status = serializers.SerializerMethodField()
    charged_for_id = serializers.UUIDField(
        source="charged_for.public_id", read_only=True, default=None
    )
    charged_for_reference = serializers.CharField(
        source="charged_for.reference", read_only=True, default=None
    )
    issue_date = serializers.DateField(required=False)
    lines = InvoiceLineSerializer(many=True)

    class Meta:
        model = Invoice
        fields = [
            "id",
            "organization_id",
            "reference",
            "tenant",
            "tenant_name",
            "tenant_phone",
            "lease",
            "lease_reference",
            "unit_name",
            "property_name",
            "period_start",
            "issue_date",
            "due_date",
            "total",
            "amount_paid",
            "balance",
            "status",
            "days_overdue",
            "payment_pending",
            "fiscal_status",
            "charged_for_id",
            "charged_for_reference",
            "is_opening_balance",
            "lines",
            "notes",
            "voided_at",
            "created_at",
            "updated_at",
        ]
        read_only_fields = [
            "reference",
            "period_start",
            "is_opening_balance",
            "total",
            "amount_paid",
            "status",
            "voided_at",
        ]

    def get_fields(self):
        fields = super().get_fields()
        fields["tenant"].queryset = scoped(self, Tenant)
        fields["lease"].queryset = scoped(self, Lease)
        if self.instance is not None:
            # Issued invoices are records: only the note can change. Corrections
            # are made by voiding and re-issuing.
            for name in ("tenant", "lease", "issue_date", "due_date", "lines"):
                fields[name].read_only = True
        return fields

    def get_days_overdue(self, obj):
        if obj.status not in Invoice.UNPAID_STATUSES:
            return 0
        return max(0, (timezone.localdate() - obj.due_date).days)

    def get_fiscal_status(self, obj):
        # Where the invoice stands with ZRA Smart Invoice; None when it was
        # never sent (Smart Invoice off, or a deposit-only invoice).
        receipts = {receipt.kind: receipt for receipt in obj.fiscal_receipts.all()}
        refund = receipts.get(FiscalReceipt.Kind.REFUND)
        sale = receipts.get(FiscalReceipt.Kind.SALE)
        if refund and refund.status != FiscalReceipt.Status.ISSUED:
            return refund.status
        if refund:
            return "credited"
        return sale.status if sale else None

    def validate_lines(self, value):
        if not value:
            raise serializers.ValidationError("Add at least one charge.")
        return value

    def sees_every_property(self):
        from apps.common.property_scope import property_scope

        request = self.context.get("request")
        return bool(request and property_scope(request).everything)

    def validate(self, attrs):
        if self.instance is not None:
            return attrs
        lease = attrs.get("lease")
        if lease and lease.tenant_id != attrs["tenant"].id:
            raise serializers.ValidationError({"lease": ["This lease belongs to another tenant."]})
        if lease is None and not self.sees_every_property():
            # A charge with no lease belongs to no property, so only a property
            # admin can raise one; a manager's charge follows the tenant's lease.
            raise serializers.ValidationError(
                {"tenant": ["Choose a tenant with a lease at one of your properties."]}
            )
        attrs.setdefault("issue_date", timezone.localdate())
        if attrs["due_date"] < attrs["issue_date"]:
            raise serializers.ValidationError(
                {"due_date": ["Due date cannot be before the issue date."]}
            )
        return attrs

    def create(self, validated_data):
        return create_invoice(**validated_data)


class InvoiceDetailSerializer(InvoiceSerializer):
    payments = PaymentSerializer(many=True, read_only=True)
    fiscal_receipts = FiscalReceiptSerializer(many=True, read_only=True)
    issuer = serializers.SerializerMethodField()
    tenant_tpin = serializers.CharField(source="tenant.tpin", read_only=True)
    tenant_email = serializers.CharField(source="tenant.email", read_only=True)
    # Tenant-reported payments still to confirm: warn before recording by hand.
    pending_proofs = serializers.SerializerMethodField()

    class Meta(InvoiceSerializer.Meta):
        fields = [
            *InvoiceSerializer.Meta.fields,
            "tenant_tpin",
            "tenant_email",
            "payments",
            "fiscal_receipts",
            "issuer",
            "pending_proofs",
        ]

    def get_pending_proofs(self, obj):
        from .proofs import matching_proofs

        return [
            {
                "id": str(row.public_id),
                "number": row.number,
                "amount": f"{row.amount:.2f}",
                "paid_on": row.paid_on.isoformat(),
                "method": row.method,
                "reference": row.reference,
            }
            for row in matching_proofs(obj)
        ]

    def get_issuer(self, obj):
        """Who the printed invoice is from."""
        return receipt_issuer(obj.organization, self.context.setdefault("issuer_cache", {}))


class RecordPaymentSerializer(serializers.Serializer):
    amount = serializers.DecimalField(max_digits=12, decimal_places=2)
    method = serializers.ChoiceField(choices=Payment.RECEIVED_METHODS)
    paid_on = serializers.DateField(required=False)
    reference = serializers.CharField(max_length=80, required=False, allow_blank=True, default="")
    notes = serializers.CharField(required=False, allow_blank=True, default="")

    def validate_paid_on(self, value):
        if value > timezone.localdate():
            raise serializers.ValidationError("Payment date cannot be in the future.")
        return value


class RecordTenantPaymentSerializer(RecordPaymentSerializer):
    advance_review = serializers.RegexField(r"^[0-9a-f]{64}$", required=False)
    tenant = serializers.UUIDField()
    # Made once per attempt by the screen; repeating it never pays twice.
    operation_id = serializers.UUIDField()
    # Optionally limit the payment to these invoices (their public ids).
    invoices = serializers.ListField(
        child=serializers.UUIDField(), required=False, allow_empty=False, max_length=36
    )
    # Bill the lease's coming months for any money beyond what is owed.
    advance = serializers.BooleanField(required=False, default=False)


class PaymentPlanSerializer(serializers.Serializer):
    tenant = serializers.UUIDField()
    amount = serializers.DecimalField(
        max_digits=12, decimal_places=2, required=False, default=Decimal("0"), min_value=0
    )


class GenerateInvoicesSerializer(serializers.Serializer):
    period = serializers.CharField(help_text="Month to bill, as YYYY-MM.")

    def validate_period(self, value):
        match = re.fullmatch(r"(\d{4})-(\d{2})", value.strip())
        if not match or not 1 <= int(match.group(2)) <= 12 or int(match.group(1)) < 1:
            raise serializers.ValidationError("Use the format YYYY-MM, for example 2026-11.")
        period = date(int(match.group(1)), int(match.group(2)), 1)
        today = timezone.localdate()
        months_ahead = (period.year - today.year) * 12 + period.month - today.month
        if months_ahead > 1:
            raise serializers.ValidationError("You can bill this month or next month at most.")
        return period


class PaymentInstructionSerializer(OrganizationScopedSerializer):
    class Meta:
        model = PaymentInstruction
        fields = [
            "id",
            "kind",
            "account_name",
            "bank_name",
            "branch",
            "account_number",
            "network",
            "phone",
            "note",
            "position",
        ]

    def validate(self, attrs):
        merged = {
            field: attrs.get(field, getattr(self.instance, field, ""))
            for field in self.Meta.fields
            if field != "id"
        }
        errors = {}
        if not (merged["account_name"] or "").strip():
            errors["account_name"] = "Enter the name on the account."
        if merged["kind"] == PaymentInstruction.Kind.BANK:
            if not (merged["bank_name"] or "").strip():
                errors["bank_name"] = "Enter the bank."
            number = re.sub(r"\s", "", merged["account_number"] or "")
            if not re.fullmatch(r"\d{6,20}", number):
                errors["account_number"] = "Enter the account number using digits only."
            attrs.update(network="", phone="", account_number=number)
        else:
            phone = normalize_zambian_mobile(merged["phone"])
            if not phone:
                errors["phone"] = "Enter a valid Zambian mobile number."
            elif not detect_operator(phone):
                errors["phone"] = "We do not recognise this number's mobile network."
            # The network is always read from the number, never chosen.
            attrs["network"] = detect_operator(phone) or ""
            attrs.update(bank_name="", branch="", account_number="", phone=phone or "")
        if errors:
            raise serializers.ValidationError(errors)
        return attrs


def month_value(value):
    """`2026-01`, `2026-01-15`, `Jan 2026` or `January 2026` -> the first of that month."""
    text = str(value).strip()
    for pattern in ("%Y-%m", "%Y-%m-%d", "%b %Y", "%B %Y", "%m/%Y"):
        try:
            return datetime.strptime(text, pattern).date().replace(day=1)
        except ValueError:
            continue
    raise serializers.ValidationError("Use a month such as 2026-01 or Jan 2026.")


class HistoryRowSerializer(serializers.Serializer):
    month = serializers.CharField(max_length=20)
    amount = serializers.DecimalField(max_digits=12, decimal_places=2, min_value=Decimal("0.01"))
    paid_on = serializers.DateField()
    method = serializers.ChoiceField(choices=Payment.RECEIVED_METHODS)
    reference = serializers.CharField(max_length=80, required=False, allow_blank=True, default="")
    notes = serializers.CharField(max_length=2000, required=False, allow_blank=True, default="")

    def validate_month(self, value):
        return month_value(value)

    def validate_paid_on(self, value):
        if value > timezone.localdate():
            raise serializers.ValidationError("Payment date cannot be in the future.")
        return value


class RecordHistorySerializer(serializers.Serializer):
    tenant = serializers.UUIDField()
    review = serializers.RegexField(r"^[0-9a-f]{64}$", required=False)
    operation_id = serializers.UUIDField(required=False)
    rows = HistoryRowSerializer(many=True, allow_empty=False, max_length=MAX_HISTORY_ROWS)


class BulkHistoryRowSerializer(HistoryRowSerializer):
    nrc = serializers.CharField(max_length=40, allow_blank=True, default="")
    phone = serializers.CharField(max_length=40, allow_blank=True, default="")
    property = serializers.CharField(max_length=180, allow_blank=True, default="")
    unit = serializers.CharField(max_length=120, allow_blank=True, default="")

    def validate_nrc(self, value):
        from .bulk_history import normalize_nrc

        value = normalize_nrc(value)
        if value and (len(value) != 9 or not value.isascii() or not value.isdigit()):
            raise serializers.ValidationError("Enter a full NRC, for example 123456/10/1.")
        return value

    def validate_phone(self, value):
        from apps.tenants.phone import normalize_phone_number

        if not value:
            return ""
        normalized = normalize_phone_number(value)
        if normalized is None:
            raise serializers.ValidationError("Enter a valid tenant phone number.")
        return normalized

    def validate(self, attrs):
        if not attrs["nrc"] and not attrs["phone"]:
            raise serializers.ValidationError("Enter the tenant's NRC or phone number.")
        return attrs


class BulkHistorySerializer(serializers.Serializer):
    rows = BulkHistoryRowSerializer(many=True, allow_empty=False, max_length=100)
    operation_id = serializers.UUIDField(required=False)
    review = serializers.RegexField(r"^[0-9a-f]{64}$", required=False)


class ChecklistRowSerializer(serializers.Serializer):
    row = serializers.RegexField(r"^(invoice|lease):[0-9a-f-]{36}$", max_length=60)
    amount = serializers.DecimalField(max_digits=12, decimal_places=2, min_value=Decimal("0.01"))
    paid_on = serializers.DateField()
    method = serializers.ChoiceField(choices=Payment.RECEIVED_METHODS)
    reference = serializers.CharField(max_length=80, required=False, allow_blank=True, default="")

    def validate_paid_on(self, value):
        if value > timezone.localdate():
            raise serializers.ValidationError("Payment date cannot be in the future.")
        return value

    def validate_reference(self, value):
        return value.strip()


class MonthChecklistSerializer(serializers.Serializer):
    property = serializers.UUIDField()
    month = serializers.CharField(max_length=20)
    send_receipts = serializers.BooleanField(default=False)
    rows = ChecklistRowSerializer(many=True, allow_empty=False, max_length=100)
    operation_id = serializers.UUIDField(required=False)
    review = serializers.RegexField(r"^[0-9a-f]{64}$", required=False)

    def validate_month(self, value):
        return month_value(value)
