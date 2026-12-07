"""Droit de menu « Charges mensuelles » : ajouté au Comptable et au
Super-Admin existants (sans toucher à leurs autres réglages)."""
from django.db import migrations

FULL = ['voir', 'creer', 'modifier', 'supprimer']


def forwards(apps, schema_editor):
    Role = apps.get_model('core', 'Role')
    for name in ('Comptable', 'Super-Administrateur'):
        role = Role.objects.filter(name=name).first()
        if role:
            perms = dict(role.permissions or {})
            perms.setdefault('charges', list(FULL))
            role.permissions = perms
            role.save(update_fields=['permissions'])


class Migration(migrations.Migration):
    dependencies = [('finance', '0021_charges_mensuelles'), ('core', '0022_referentiel_roles_2026')]
    operations = [migrations.RunPython(forwards, migrations.RunPython.noop)]
