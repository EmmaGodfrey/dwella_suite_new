from django.db import migrations


def keep_credit_for_open_signing(apps, schema_editor):
    """Workspaces with a lease open for signing keep the Dwella credit.

    The credit setting is part of a lease's frozen source. Adding it with the new
    default (off) would change the source of every lease already ready or out for
    signing, and signing would refuse it as changed. Turning it on for just these
    workspaces keeps those leases valid; they can switch it off in settings.
    """
    Organization = apps.get_model("organizations", "Organization")
    DocumentVersion = apps.get_model("documents", "DocumentVersion")
    open_leases = DocumentVersion.objects.filter(
        kind="lease", status__in=["ready", "signing"]
    ).values("lease__organization_id")
    Organization.objects.filter(pk__in=open_leases).update(show_dwella_credit=True)


class Migration(migrations.Migration):
    dependencies = [
        ("documents", "0004_store_unsigned_original_once"),
        ("organizations", "0011_show_dwella_credit"),
    ]

    operations = [migrations.RunPython(keep_credit_for_open_signing, migrations.RunPython.noop)]
