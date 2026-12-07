from datetime import date, datetime
from decimal import Decimal

from django.utils import timezone
from rest_framework.test import APIClient, APITestCase

from core.constants import ROLE_CAISSIER, ROLE_COMPTABLE, ROLE_DEVELOPER
from core.models import Role, User
from finance.analytics import charges_in_range, period_bounds
from finance.models import DisbursementRequest, Invoice, MonthlyCharge, Payment


def _api(email, role):
    user = User.objects.create(email=email)
    user.roles.add(Role.objects.get_or_create(name=role)[0])
    api = APIClient()
    api.force_authenticate(user=user)
    return api, user


class PeriodTests(APITestCase):
    def test_bounds(self):
        self.assertEqual(period_bounds('quarter', 2026, 2)[:2], (date(2026, 4, 1), date(2026, 6, 30)))
        self.assertEqual(period_bounds('semester', 2026, 2)[:2], (date(2026, 7, 1), date(2026, 12, 31)))
        self.assertEqual(period_bounds('month', 2026, 2)[:2], (date(2026, 2, 1), date(2026, 2, 28)))
        self.assertEqual(period_bounds('year', 2026, 1)[:2], (date(2026, 1, 1), date(2026, 12, 31)))

    def test_recurring_and_one_off_charges(self):
        MonthlyCharge.objects.create(label='Loyer', category='LOYER', amount=Decimal('300000'), month=date(2026, 1, 1),
                                     recurring=True, end_month=date(2026, 4, 1))
        MonthlyCharge.objects.create(label='Imprimante', category='FOURNITURES', amount=Decimal('50000'), month=date(2026, 3, 1))
        total, detail = charges_in_range(*period_bounds('quarter', 2026, 1)[:2])
        self.assertEqual(total, Decimal('950000'))  # 3 loyers + 1 achat
        total, _ = charges_in_range(*period_bounds('quarter', 2026, 2)[:2])
        self.assertEqual(total, Decimal('300000'))  # avril seulement

    def test_dashboard_period_totals_and_permissions(self):
        api, user = _api('cpt-an@x.dev', ROLE_COMPTABLE)
        inv = Invoice.objects.create(client_name='C', amount_ht=Decimal('1000'), status=Invoice.Status.VALIDEE)
        Payment.objects.create(invoice=inv, amount=Decimal('500000'), payment_date=date(2026, 5, 10),
                               payment_method='VIREMENT', status=Payment.Status.RECU)
        Payment.objects.create(invoice=inv, amount=Decimal('1000'), payment_date=date(2026, 8, 10),
                               payment_method='VIREMENT', status=Payment.Status.RECU)
        DisbursementRequest.objects.create(requested_by=user, amount=Decimal('120000'), beneficiary='B', reason='R',
                                           status=DisbursementRequest.Status.EXECUTE,
                                           executed_at=timezone.make_aware(datetime(2026, 6, 2, 10)))
        MonthlyCharge.objects.create(label='Internet', category='TELECOM', amount=Decimal('30000'), month=date(2026, 4, 1), recurring=True)
        body = api.get('/api/v1/finance/dashboard/?period=quarter&year=2026&index=2').json()
        self.assertEqual(body['period']['label'], 'T2 2026')
        self.assertEqual(Decimal(body['cashed_in']), Decimal('500000'))
        self.assertEqual(Decimal(body['paid_out']), Decimal('120000'))
        self.assertEqual(Decimal(body['charges']), Decimal('90000'))
        self.assertEqual(Decimal(body['net']), Decimal('290000'))
        self.assertEqual(api.get('/api/v1/finance/dashboard/?period=week').status_code, 400)
        dev, _ = _api('dev-an@x.dev', ROLE_DEVELOPER)
        self.assertEqual(dev.get('/api/v1/finance/dashboard/').status_code, 403)

    def test_monthly_charges_crud_is_finance_only(self):
        api, _ = _api('cpt-ch@x.dev', ROLE_COMPTABLE)
        res = api.post('/api/v1/finance/monthly-charges/', {'label': 'Loyer', 'category': 'LOYER', 'amount': '250000',
                                                            'month': '2026-12-15', 'recurring': True}, format='json')
        self.assertEqual(res.status_code, 201, res.content)
        self.assertEqual(res.json()['month'], '2026-12-01')
        caissier, _ = _api('cai-ch@x.dev', ROLE_CAISSIER)
        self.assertEqual(caissier.get('/api/v1/finance/monthly-charges/').status_code, 403)


class CashBalanceTests(APITestCase):
    def test_balance_follows_entries(self):
        from treasury.models import CashEntry
        api, _ = _api('cai-bal@x.dev', ROLE_CAISSIER)
        CashEntry.objects.create(type='ENTREE', source='CLIENT_ESPECES', amount=Decimal('100000'))
        CashEntry.objects.create(type='SORTIE', source='DEPENSE_OPERATIONNELLE', amount=Decimal('35000'))
        body = api.get('/api/v1/treasury/cash-balance/').json()
        self.assertEqual(Decimal(body['balance']), Decimal('65000'))
        self.assertEqual(body['unreconciled'], 2)
