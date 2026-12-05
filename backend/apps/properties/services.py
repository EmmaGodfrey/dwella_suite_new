"""Delete, archive and restore for properties and units.

The rule: nothing that has history is ever hard-deleted. A property or unit with
leases, invoices or repair requests is archived instead (hidden, history kept).
Only an empty one can be deleted.
"""

from django.db import transaction
from django.db.models import Q

from apps.billing.models import Invoice
from apps.leases.models import Lease
from apps.maintenance.models import MaintenanceRequest

from .models import Property, Unit


# Lock order. Archive, restore and delete: workspace -> property -> units (they never lock a
# lease, so they cannot cross the payment flow's lease -> invoice -> workspace order).
# Writes that attach to a property or unit (unit create/move, lease create/renew/move) take
# only property -> unit, after whatever they already held (create_lease: workspace first, as
# imports do; renewal: its lease first). Moves lock both properties in id order. Imports and
# capacity checks hold the workspace, so they queue behind an archive. Never lock a unit with
# select_related("property"): that would lock the property second and invert the order.
def lock_workspace(organization_id):
    from apps.organizations.models import Organization

    return Organization.objects.select_for_update().get(pk=organization_id)


def lock_property(pk):
    return Property.objects.select_for_update().get(pk=pk)


def lock_unit(pk):
    """The unit locked after its property (loaded onto it), re-read under the lock."""
    for _ in range(3):
        property_id = Unit.objects.filter(pk=pk).values_list("property_id", flat=True).get()
        property = lock_property(property_id)
        unit = Unit.objects.select_for_update().get(pk=pk)
        if unit.property_id == property_id:  # not moved to another property meanwhile
            unit.property = property
            return unit
    raise Unit.DoesNotExist


class NotAllowed(Exception):
    """A delete or archive the rules refuse; `code` and `counts` explain why."""

    def __init__(self, message, code, counts):
        super().__init__(message)
        self.message = message
        self.code = code
        self.counts = counts


def _counts(*, units=None, property=None):
    """Counts of what hangs off these units (and the property itself)."""
    unit_filter = Q(unit__in=units) if units is not None else Q(pk__in=[])
    repairs = MaintenanceRequest.objects.filter(unit_filter)
    if property is not None:
        repairs = MaintenanceRequest.objects.filter(unit_filter | Q(property=property))
    leases = Lease.objects.filter(unit_filter)
    return {
        "leases": leases.count(),
        "open_leases": leases.filter(status__in=Lease.OPEN_STATUSES).count(),
        "invoices": Invoice.objects.filter(unit_filter).count(),
        "repairs": repairs.count(),
    }


def property_connections(property):
    counts = _counts(units=property.units.all(), property=property)
    counts["units"] = property.units.count()
    return counts


def unit_connections(unit):
    return _counts(units=Unit.objects.filter(pk=unit.pk))


def _has_history(counts):
    return bool(counts["leases"] or counts["invoices"] or counts["repairs"])


def _history_text(counts):
    parts = [
        f"{counts[key]} {label}"
        for key, label in (
            ("leases", "lease(s)"),
            ("invoices", "invoice(s)"),
            ("repairs", "repair request(s)"),
        )
        if counts[key]
    ]
    return ", ".join(parts)


def _refuse_delete(kind, counts):
    raise NotAllowed(
        f"This {kind} has {_history_text(counts)}, so it cannot be deleted. Archive it instead: "
        "it is hidden from lists and new leases, and its history is kept.",
        "has_history",
        counts,
    )


def _refuse_open_lease(kind, counts):
    raise NotAllowed(
        f"This {kind} has {counts['open_leases']} lease(s) that are draft, "
        "awaiting signature or active. "
        "End or move those leases first, then archive.",
        "open_lease",
        counts,
    )


@transaction.atomic
def delete_property(property):
    lock_workspace(property.organization_id)
    property = lock_property(property.pk)
    list(property.units.select_for_update().values_list("pk", flat=True))
    counts = property_connections(property)
    if _has_history(counts):
        _refuse_delete("property", counts)
    property.delete()  # its empty units go with it
    return counts


@transaction.atomic
def archive_property(property):
    lock_workspace(property.organization_id)
    property = lock_property(property.pk)
    # Lock its units before counting leases: a lease being written for one of them
    # either finishes first (and is counted) or waits and then finds the unit archived.
    list(property.units.select_for_update().values_list("pk", flat=True))
    counts = property_connections(property)
    if counts["open_leases"]:
        _refuse_open_lease("property", counts)
    property.management_status = Property.ManagementStatus.ARCHIVED
    property.is_active = False
    property.save(update_fields=["management_status", "is_active", "updated_at"])
    property.units.filter(is_active=True).update(is_active=False, archived_with_property=True)
    return property


@transaction.atomic
def restore_property(property):
    lock_workspace(property.organization_id)
    property = lock_property(property.pk)
    property.management_status = Property.ManagementStatus.MANAGED
    property.is_active = True
    property.save(update_fields=["management_status", "is_active", "updated_at"])
    property.units.filter(archived_with_property=True).update(
        is_active=True, archived_with_property=False
    )
    return property


@transaction.atomic
def delete_unit(unit):
    lock_workspace(unit.organization_id)
    unit = lock_unit(unit.pk)
    counts = unit_connections(unit)
    if _has_history(counts):
        _refuse_delete("unit", counts)
    unit.delete()
    return counts


@transaction.atomic
def archive_unit(unit):
    lock_workspace(unit.organization_id)
    unit = lock_unit(unit.pk)
    counts = unit_connections(unit)
    if counts["open_leases"]:
        _refuse_open_lease("unit", counts)
    unit.is_active = False
    unit.archived_with_property = False
    unit.save(update_fields=["is_active", "archived_with_property", "updated_at"])
    return unit


@transaction.atomic
def restore_unit(unit):
    lock_workspace(unit.organization_id)
    unit = lock_unit(unit.pk)
    if not unit.property.is_active:
        raise NotAllowed(
            "Restore the property first; its archived units come back with it.",
            "property_archived",
            unit_connections(unit),
        )
    unit.is_active = True
    unit.save(update_fields=["is_active", "updated_at"])
    return unit


def usable_for_new_work(unit):
    """A unit new leases and units can be attached to: it and its property are not archived."""
    return unit.is_active and unit.property.is_active
