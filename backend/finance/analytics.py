"""Analytique Finance par période : mois, trimestre, semestre ou année.

Encaissé = versements clients reçus ou enregistrés (date de paiement).
Décaissé = besoins exécutés (date d'exécution).
Charges  = charges mensuelles saisies (ponctuelles + récurrentes actives).
Solde de la période = encaissé − décaissé − charges."""
from datetime import date
from decimal import Decimal

from django.db.models import Sum

ZERO = Decimal('0')
PERIODS = {'month': 1, 'quarter': 3, 'semester': 6, 'year': 12}


def period_bounds(period: str, year: int, index: int) -> tuple[date, date, str]:
    months = PERIODS.get(period, 12)
    count = 12 // months
    index = max(1, min(index or 1, count))
    first_month = (index - 1) * months + 1
    start = date(year, first_month, 1)
    last_month = first_month + months - 1
    end = date(year + 1, 1, 1) if last_month == 12 else date(year, last_month + 1, 1)
    end = date.fromordinal(end.toordinal() - 1)
    labels = {
        'month': start.strftime('%m/%Y'),
        'quarter': f'T{index} {year}',
        'semester': f'S{index} {year}',
        'year': str(year),
    }
    return start, end, labels.get(period, str(year))


def _months_between(start: date, end: date):
    current = start.replace(day=1)
    while current <= end:
        yield current
        current = date(current.year + (current.month == 12), current.month % 12 + 1, 1)


def charges_in_range(start: date, end: date) -> tuple[Decimal, dict]:
    """Total des charges sur la période et détail par catégorie (libellés)."""
    from finance.models import MonthlyCharge
    total = ZERO
    by_category: dict[str, Decimal] = {}
    labels = dict(MonthlyCharge.Category.choices)
    for charge in MonthlyCharge.objects.filter(month__lte=end):
        months = 0
        for m in _months_between(start, end):
            if charge.recurring:
                if charge.month <= m and (charge.end_month is None or m <= charge.end_month):
                    months += 1
            elif charge.month == m:
                months += 1
        if months:
            amount = charge.amount * months
            total += amount
            name = labels.get(charge.category, charge.category)
            by_category[name] = by_category.get(name, ZERO) + amount
    return total, by_category


def period_summary(start: date, end: date) -> dict:
    from finance.models import DisbursementRequest, Payment
    cashed_in = Payment.objects.filter(
        status__in=[Payment.Status.RECU, Payment.Status.ENREGISTRE],
        payment_date__gte=start, payment_date__lte=end,
    ).aggregate(t=Sum('amount'))['t'] or ZERO
    executed = DisbursementRequest.objects.filter(
        status=DisbursementRequest.Status.EXECUTE,
        executed_at__date__gte=start, executed_at__date__lte=end,
    )
    paid_out = executed.aggregate(t=Sum('amount'))['t'] or ZERO
    charges, charges_by_category = charges_in_range(start, end)
    by_project = {}
    for row in executed.filter(project__isnull=False).values('project__name').annotate(total=Sum('amount')).order_by('-total'):
        by_project[row['project__name']] = str(row['total'])
    return {
        'cashed_in': str(cashed_in),
        'paid_out': str(paid_out),
        'charges': str(charges),
        'charges_by_category': {k: str(v) for k, v in sorted(charges_by_category.items(), key=lambda kv: -kv[1])},
        'net': str(cashed_in - paid_out - charges),
        'disbursements_by_project': by_project,
    }
