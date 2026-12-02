"""Liste des taxes des devis et factures : une seule liste, réglable dans les
paramètres des documents (ajouter, modifier, supprimer une taxe).

Stockage (finance.FinanceSettings) : la TPS et la CSS gardent leurs champs
propres (vat_rate, css_rate) parce que la déclaration de TPS, les écritures
comptables et le QR code fiscal s'appuient dessus ; toutes les autres taxes
vont dans extra_taxes. Vu de l'utilisateur, c'est une seule liste :

    [{'name': 'TPS', 'percent': '18'}, {'name': 'CSS', 'percent': '1'},
     {'name': 'Taxe communale', 'percent': '2'}]

Supprimer la TPS ou la CSS met son taux à 0 (elle n'apparaît plus sur les
nouveaux documents) ; la rajouter lui redonne un taux. Les devis en
BROUILLON suivent automatiquement la liste (refresh_draft_quotes) ; les
devis envoyés et les factures émises gardent les taxes de leur émission.

Toute modification est tracée dans le journal d'audit et notifiée aux
personnes qui émettent ou suivent les devis et factures."""
from decimal import Decimal, InvalidOperation

from rest_framework import serializers

HUNDRED = Decimal('100')
SPECIAL = ('TPS', 'CSS')


def _percent_str(value: Decimal) -> str:
    value = Decimal(value).normalize()
    return f'{value:f}'


def tax_list(settings_obj=None) -> list[dict]:
    """Taxes en vigueur, dans l'ordre : TPS, CSS, puis les autres."""
    from finance.models import FinanceSettings
    settings_obj = settings_obj or FinanceSettings.load()
    taxes = []
    if settings_obj.vat_rate:
        taxes.append({'name': 'TPS', 'percent': _percent_str(Decimal(settings_obj.vat_rate) * HUNDRED)})
    if settings_obj.css_rate:
        taxes.append({'name': 'CSS', 'percent': _percent_str(Decimal(settings_obj.css_rate) * HUNDRED)})
    for tax in settings_obj.extra_taxes or []:
        if isinstance(tax, dict) and tax.get('enabled', True) and tax.get('name'):
            taxes.append({'name': tax['name'], 'percent': _percent_str(Decimal(str(tax.get('percent') or 0)))})
    return taxes


def extra_taxes_of(taxes: list[dict]) -> list[dict]:
    """Les taxes autres que la TPS et la CSS, au format des documents."""
    return [{'name': t['name'], 'percent': t['percent']} for t in taxes if t['name'].upper() not in SPECIAL]


def clean_tax_list(value) -> list[dict]:
    """Validation : nom obligatoire et unique, taux entre 0 et 100 % (CSS :
    20 % au plus)."""
    from finance.models import MAX_CSS_RATE
    if not isinstance(value, list):
        raise serializers.ValidationError('Liste de taxes attendue.')
    cleaned, names = [], set()
    for tax in value:
        if not isinstance(tax, dict):
            raise serializers.ValidationError('Taxe invalide.')
        name = ' '.join(str(tax.get('name') or '').split())[:60]
        if not name:
            raise serializers.ValidationError('Chaque taxe doit avoir un nom.')
        if name.upper() == 'TVA':  # ancien libellé : c'est la TPS
            name = 'TPS'
        if name.upper() in SPECIAL:
            name = name.upper()
        if name.lower() in names:
            raise serializers.ValidationError(f'La taxe « {name} » apparaît deux fois.')
        names.add(name.lower())
        try:
            percent = Decimal(str(tax.get('percent')).replace(',', '.'))
        except (InvalidOperation, ValueError):
            raise serializers.ValidationError(f'Taux invalide pour « {name} ».')
        if not Decimal('0') < percent <= HUNDRED:
            raise serializers.ValidationError(f'Le taux de « {name} » doit être compris entre 0 et 100 %.')
        if name == 'CSS' and percent / HUNDRED > MAX_CSS_RATE:
            raise serializers.ValidationError('Le taux de la CSS ne peut pas dépasser 20 %.')
        # Précision des champs dédiés : TPS en % entiers, CSS au dixième.
        if name == 'TPS' and percent != percent.to_integral_value():
            raise serializers.ValidationError('Le taux de TPS s’exprime en pourcentage entier (ex. 18 %).')
        if name == 'CSS' and (percent * 10) != (percent * 10).to_integral_value():
            raise serializers.ValidationError('Le taux de la CSS s’exprime au dixième de pourcent près (ex. 1 % ou 1,5 %).')
        if name not in SPECIAL and (percent * 100) != (percent * 100).to_integral_value():
            raise serializers.ValidationError(f'Le taux de « {name} » accepte au plus deux décimales.')
        cleaned.append({'name': name, 'percent': _percent_str(percent)})
    return cleaned


def describe_changes(before: list[dict], after: list[dict]) -> list[str]:
    """« TPS : 18 % → 19 % », « Ajout : Taxe X (2 %) », « Retrait : CSS (1 %) »."""
    old = {t['name']: t['percent'] for t in before}
    new = {t['name']: t['percent'] for t in after}
    changes = []
    for name, percent in new.items():
        if name not in old:
            changes.append(f'Ajout : {name} ({percent} %)')
        elif Decimal(old[name]) != Decimal(percent):
            changes.append(f'{name} : {old[name]} % → {percent} %')
    for name, percent in old.items():
        if name not in new:
            changes.append(f'Retrait : {name} ({percent} %)')
    return changes


def save_tax_list(taxes: list[dict], user=None, ip_address=None) -> list[str]:
    """Enregistre la liste (déjà validée), trace et notifie. Renvoie la
    description des changements (vide si rien n'a changé)."""
    from finance.models import FinanceSettings
    settings_obj = FinanceSettings.load()
    before = tax_list(settings_obj)

    by_name = {t['name']: Decimal(t['percent']) for t in taxes}
    settings_obj.vat_rate = by_name.get('TPS', Decimal('0')) / HUNDRED
    settings_obj.css_rate = by_name.get('CSS', Decimal('0')) / HUNDRED
    settings_obj.extra_taxes = [{**t, 'enabled': True} for t in extra_taxes_of(taxes)]
    settings_obj.save()

    after = tax_list(settings_obj)
    changes = describe_changes(before, after)
    if changes:
        # Mise à jour automatique : les devis en brouillon prennent la
        # nouvelle liste et leurs totaux sont recalculés.
        refresh_draft_quotes()
        notify_tax_change(before, after, changes, user, ip_address)
    return changes


def _same_taxes(obj, current) -> bool:
    def norm(extras):
        return [(str(t.get('name')), str(Decimal(str(t.get('percent') or 0)).normalize())) for t in (extras or [])]
    return (
        Decimal(obj.vat_rate or 0) == Decimal(current['vat_rate'] or 0)
        and Decimal(obj.css_rate or 0) == Decimal(current['css_rate'] or 0)
        and norm(obj.extra_taxes) == norm(current['extra_taxes'])
    )


def sync_stale_drafts() -> int:
    """Brouillons (devis et factures) dont les taxes ne correspondent plus à
    la liste en vigueur — par exemple créés avant un changement de taxes :
    réalignés et recalculés. Appelé à la consultation des listes et fiches,
    pour que le système et les documents affichent toujours les mêmes
    montants."""
    from finance.models import Invoice
    from marketing.models import Quote
    current = document_taxes()
    count = 0
    for quote in Quote.objects.filter(status=Quote.Status.BROUILLON):
        if not _same_taxes(quote, current):
            for key, value in current.items():
                setattr(quote, key, value)
            quote.save(update_fields=list(current.keys()))
            quote.recalculate_totals()
            count += 1
    for invoice in Invoice.objects.filter(status=Invoice.Status.BROUILLON).select_related('client'):
        keep_no_vat = invoice.client_id and not invoice.client.vat_subject
        wanted = dict(current, vat_rate=invoice.vat_rate) if keep_no_vat else current
        if not _same_taxes(invoice, wanted):
            for key, value in wanted.items():
                setattr(invoice, key, [dict(t) for t in value] if key == 'extra_taxes' else value)
            invoice.save()
            count += 1
    return count


def refresh_draft_quotes() -> int:
    """Applique les taxes en vigueur à tous les devis en BROUILLON et
    recalcule leurs totaux. Les devis envoyés, acceptés ou refusés gardent
    les taxes annoncées au client."""
    from finance.models import Invoice
    from marketing.models import Quote
    current = document_taxes()
    count = 0
    for quote in Quote.objects.filter(status=Quote.Status.BROUILLON):
        for key, value in current.items():
            setattr(quote, key, value)
        quote.save(update_fields=list(current.keys()))
        quote.recalculate_totals()
        count += 1
    # Factures en brouillon : mêmes taxes ; Invoice.save recalcule TPS, CSS,
    # autres taxes et TTC. Une facture validée ne change jamais.
    for invoice in Invoice.objects.filter(status=Invoice.Status.BROUILLON).select_related('client'):
        # Client non assujetti à la TPS : la facture reste sans TPS.
        keep_no_vat = invoice.client_id and not invoice.client.vat_subject
        for key, value in current.items():
            if key == 'vat_rate' and keep_no_vat:
                continue
            setattr(invoice, key, [dict(t) for t in value] if key == 'extra_taxes' else value)
        invoice.save()
        count += 1
    return count


def notify_tax_change(before, after, changes, user=None, ip_address=None):
    """Journal d'audit + notification (in-app et push) à ceux qui émettent
    ou suivent les devis et factures, et au gérant."""
    from core.constants import (
        ROLE_COMMERCIAL, ROLE_COMPTABLE, ROLE_RESPONSABLE_ADMINISTRATIF,
        ROLE_RESPONSABLE_MARKETING_COM, ROLE_RESPONSABLE_OPERATIONS, ROLE_SUPER_ADMIN,
    )
    from core.models import AuditLog, User
    from core.notifications import notify
    from core.permissions import gerant_recipients

    AuditLog.objects.log_action(
        user, 'TAXES_MODIFIEES', 'FinanceSettings', 1,
        details={'avant': before, 'apres': after, 'changements': changes},
        ip_address=ip_address,
    )

    who = ''
    if user is not None:
        who = f'{user.first_name or ""} {user.last_name or ""}'.strip() or user.email
    summary = ' ; '.join(changes)
    message = (
        f'{who + " a modifié" if who else "Modification de"} la liste des taxes des devis et factures : {summary}. '
        'Les nouveaux documents et les devis en brouillon les appliquent ; les documents déjà émis ne changent pas.'
    )
    roles = (
        ROLE_SUPER_ADMIN, ROLE_RESPONSABLE_OPERATIONS, ROLE_RESPONSABLE_ADMINISTRATIF,
        ROLE_COMPTABLE, ROLE_COMMERCIAL, ROLE_RESPONSABLE_MARKETING_COM,
    )
    recipients = {u.pk: u for u in User.objects.filter(is_active=True, roles__name__in=roles).distinct()}
    for gerant in gerant_recipients():
        recipients.setdefault(gerant.pk, gerant)
    if user is not None:
        recipients.pop(user.pk, None)
    for recipient in recipients.values():
        notify(
            user=recipient, title='Taxes des devis et factures modifiées', message=message,
            notification_type='GENERAL', link='/admin/finance/facturation',
        )


def document_taxes() -> dict:
    """Taux à figer sur un nouveau devis ou une nouvelle facture."""
    from finance.models import FinanceSettings
    settings_obj = FinanceSettings.load()
    return {
        'vat_rate': settings_obj.vat_rate,
        'css_rate': settings_obj.css_rate,
        'extra_taxes': extra_taxes_of(tax_list(settings_obj)),
    }
