"""Ajouter ou retirer une taxe met à jour automatiquement les devis en
brouillon (taxes et totaux) ; les devis envoyés gardent les leurs."""
from decimal import Decimal

from rest_framework.test import APIClient, APITestCase

from core.constants import ROLE_COMPTABLE
from core.models import Role, User
from finance.models import FinanceSettings
from marketing.models import Quote, QuoteLine


class DraftQuoteTaxesTests(APITestCase):
    def setUp(self):
        settings_obj = FinanceSettings.load()
        settings_obj.vat_rate = Decimal('0.18')
        settings_obj.css_rate = Decimal('0.01')
        settings_obj.extra_taxes = []
        settings_obj.save()
        user = User.objects.create(email='compta-draft@x.dev')
        user.roles.add(Role.objects.get_or_create(name=ROLE_COMPTABLE)[0])
        self.api = APIClient()
        self.api.force_authenticate(user=user)

    def _quote(self):
        quote = Quote.objects.create(client_name='C', vat_rate=Decimal('0.18'), css_rate=Decimal('0.01'))
        QuoteLine.objects.create(quote=quote, service_title='S', quantity=Decimal('1'), unit_price=Decimal('100000'))
        quote.refresh_from_db()
        return quote

    def _set(self, taxes):
        res = self.api.patch('/api/v1/marketing/quote-settings/', {'taxes': taxes}, format='json')
        self.assertEqual(res.status_code, 200, res.content)

    def test_add_then_remove_tax_updates_drafts_only(self):
        draft, sent = self._quote(), self._quote()
        Quote.objects.filter(pk=sent.pk).update(status=Quote.Status.ENVOYE)
        self.assertEqual(draft.total_ttc, Decimal('119000.00'))

        self._set([{'name': 'TVA', 'percent': '18'}, {'name': 'CSS', 'percent': '1'}, {'name': 'Taxe communale', 'percent': '2.5'}])
        draft.refresh_from_db()
        sent.refresh_from_db()
        self.assertEqual(draft.extra_taxes, [{'name': 'Taxe communale', 'percent': '2.5'}])
        self.assertEqual(draft.total_ttc, Decimal('121500.00'))
        self.assertEqual(sent.extra_taxes, [])
        self.assertEqual(sent.total_ttc, Decimal('119000.00'))

        self._set([{'name': 'TVA', 'percent': '18'}])  # CSS et taxe communale retirées
        draft.refresh_from_db()
        self.assertEqual(draft.extra_taxes, [])
        self.assertEqual(draft.css_rate, Decimal('0'))
        self.assertEqual(draft.total_ttc, Decimal('118000.00'))


class DraftInvoiceAndCloneTaxesTests(DraftQuoteTaxesTests):
    def test_draft_invoice_follows_list_and_validated_does_not(self):
        from finance.models import Invoice
        draft = Invoice.objects.create(client_name='D', amount_ht=Decimal('100000'), vat_rate=Decimal('0.18'), css_rate=Decimal('0.01'))
        done = Invoice.objects.create(client_name='V', amount_ht=Decimal('100000'), vat_rate=Decimal('0.18'), css_rate=Decimal('0.01'),
                                      status=Invoice.Status.VALIDEE)
        self._set([{'name': 'TVA', 'percent': '18'}, {'name': 'Taxe X', 'percent': '2'}])
        draft.refresh_from_db()
        done.refresh_from_db()
        self.assertEqual([t['name'] for t in draft.extra_taxes], ['Taxe X'])
        self.assertEqual(draft.css_rate, Decimal('0'))
        self.assertEqual(draft.amount_ttc, Decimal('120000.00'))
        self.assertEqual(done.amount_ttc, Decimal('119000.00'))

    def test_new_version_of_sent_quote_takes_current_taxes(self):
        sent = self._quote()
        Quote.objects.filter(pk=sent.pk).update(status=Quote.Status.ENVOYE)
        self._set([{'name': 'TVA', 'percent': '18'}, {'name': 'Taxe X', 'percent': '2'}])
        from core.constants import ROLE_SUPER_ADMIN
        admin = User.objects.create(email='sa-clone@x.dev')
        admin.roles.add(Role.objects.get_or_create(name=ROLE_SUPER_ADMIN)[0])
        api = APIClient()
        api.force_authenticate(user=admin)
        res = api.post(f'/api/v1/marketing/quotes/{sent.pk}/clone/', {}, format='json')
        self.assertIn(res.status_code, (200, 201), res.content)
        clone = Quote.objects.get(pk=res.json()['id'])
        self.assertEqual(clone.extra_taxes, [{'name': 'Taxe X', 'percent': '2'}])
        self.assertEqual(clone.css_rate, Decimal('0'))
        self.assertEqual(clone.total_ttc, Decimal('120000.00'))
