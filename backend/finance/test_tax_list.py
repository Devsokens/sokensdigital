"""Liste des taxes des devis et factures (paramètres des documents)."""
from decimal import Decimal
from unittest.mock import patch

from rest_framework.test import APIClient, APITestCase

from core.constants import ROLE_COMMERCIAL, ROLE_COMPTABLE, ROLE_SUPER_ADMIN
from core.models import AuditLog, Role, User
from finance.models import FinanceSettings, Invoice
from finance.taxes import document_taxes
from marketing.models import Quote, QuoteLine
from marketing.quote_pdf import render_quote_html

URL = '/api/v1/marketing/quote-settings/'


def _user(email, role):
    user = User.objects.create(email=email, first_name=email.split('@')[0])
    user.roles.add(Role.objects.get_or_create(name=role)[0])
    client = APIClient()
    client.force_authenticate(user=user)
    return user, client


class TaxListTests(APITestCase):
    def setUp(self):
        self.compta, self.client_compta = _user('compta@sokensdigital.com', ROLE_COMPTABLE)
        self.commercial, self.client_commercial = _user('com@sokensdigital.com', ROLE_COMMERCIAL)
        _user('admin@sokensdigital.com', ROLE_SUPER_ADMIN)

    def test_lists_current_taxes(self):
        taxes = self.client_compta.get(URL).json()['taxes']
        self.assertEqual([t['name'] for t in taxes], ['TPS', 'CSS'])

    @patch('core.notifications.notify')
    def test_add_modify_and_remove_taxes(self, notify):
        response = self.client_compta.patch(URL, {'taxes': [
            {'name': 'TPS', 'percent': '19'},
            {'name': 'Taxe communale', 'percent': '2,5'},
        ]}, format='json')
        self.assertEqual(response.status_code, 200, response.content)
        self.assertEqual(response.json()['taxes'], [
            {'name': 'TPS', 'percent': '19'}, {'name': 'Taxe communale', 'percent': '2.5'},
        ])
        settings_obj = FinanceSettings.load()
        self.assertEqual(settings_obj.vat_rate, Decimal('0.19'))
        self.assertEqual(settings_obj.css_rate, Decimal('0'))  # CSS supprimée

        # Notification : les autres rôles, pas l'auteur ; message détaillé.
        recipients = {call.kwargs['user'].pk for call in notify.call_args_list}
        self.assertIn(self.commercial.pk, recipients)
        self.assertNotIn(self.compta.pk, recipients)
        message = notify.call_args_list[0].kwargs['message']
        self.assertIn('TPS : 18 % → 19 %', message)
        self.assertIn('Ajout : Taxe communale (2.5 %)', message)
        self.assertIn('Retrait : CSS (1 %)', message)
        self.assertTrue(AuditLog.objects.filter(action='TAXES_MODIFIEES').exists())

    @patch('core.notifications.notify')
    def test_no_notification_without_change(self, notify):
        current = self.client_compta.get(URL).json()['taxes']
        self.client_compta.patch(URL, {'taxes': current}, format='json')
        notify.assert_not_called()

    def test_all_taxes_can_be_removed(self):
        response = self.client_compta.patch(URL, {'taxes': []}, format='json')
        self.assertEqual(response.status_code, 200)
        self.assertEqual(response.json()['taxes'], [])

    def test_commercial_cannot_change_taxes(self):
        response = self.client_commercial.patch(URL, {'taxes': []}, format='json')
        self.assertEqual(response.status_code, 400)
        self.assertEqual(FinanceSettings.load().vat_rate, Decimal('0.18'))

    def test_invalid_lists_are_refused(self):
        for taxes in (
            [{'name': '', 'percent': '2'}],
            [{'name': 'X', 'percent': '0'}],
            [{'name': 'X', 'percent': '150'}],
            [{'name': 'X', 'percent': '1'}, {'name': 'x', 'percent': '2'}],
            [{'name': 'TPS', 'percent': '18.55'}],
        ):
            response = self.client_compta.patch(URL, {'taxes': taxes}, format='json')
            self.assertEqual(response.status_code, 400, taxes)

    def test_new_quote_and_invoice_use_the_list(self):
        self.client_compta.patch(URL, {'taxes': [
            {'name': 'TPS', 'percent': '18'}, {'name': 'Taxe X', 'percent': '2'},
        ]}, format='json')
        quote = Quote.objects.create(client_name='Acme', **document_taxes())
        QuoteLine.objects.create(quote=quote, service_title='Site', quantity=1, unit_price=Decimal('100000'))
        quote.recalculate_totals()
        quote.refresh_from_db()
        self.assertEqual(quote.total_ttc, Decimal('102000.00'))  # MTTC : HT + 2 % (TPS retenue à part)
        html = render_quote_html(quote)
        self.assertIn('Taxe X 2 %', html)
        self.assertNotIn('CSS', html.split('Total HT')[-1].split('</p>')[0])

        invoice = Invoice.objects.create(
            client_name='Acme', vat_rate=quote.vat_rate, css_rate=quote.css_rate,
            extra_taxes=quote.extra_taxes, lines=[{'description': 'Site', 'quantity': 1, 'unit_price': 100000}],
        )
        self.assertEqual(invoice.amount_ttc, Decimal('102000.00'))

    def test_tps_accepts_one_decimal(self):
        """TPS à 9,5 % : enregistrée au dixième, appliquée aux nouvelles factures."""
        response = self.client_compta.patch(URL, {'taxes': [
            {'name': 'TPS', 'percent': '9,5'}, {'name': 'CSS', 'percent': '1'},
        ]}, format='json')
        self.assertEqual(response.status_code, 200, response.content)
        self.assertEqual(FinanceSettings.load().vat_rate, Decimal('0.095'))
        self.assertIn({'name': 'TPS', 'percent': '9.5'}, response.json()['taxes'])
        invoice = Invoice.objects.create(
            client_name='Acme', **document_taxes(),
            lines=[{'description': 'Site', 'quantity': 1, 'unit_price': 100000}],
        )
        self.assertEqual(invoice.amount_ttc, Decimal('101000.00'))  # MTTC : + 1 000 CSS
        self.assertEqual(invoice.vat_amount, Decimal('9595.00'))  # 9,5 % du MTTC, retenue
        self.assertEqual(invoice.net_to_pay, Decimal('91405.00'))
