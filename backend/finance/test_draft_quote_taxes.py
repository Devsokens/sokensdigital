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
        # TPS retenue à la source : TTC = MTTC = HT + CSS.
        self.assertEqual(draft.total_ttc, Decimal('101000.00'))

        self._set([{'name': 'TPS', 'percent': '18'}, {'name': 'CSS', 'percent': '1'}, {'name': 'Taxe communale', 'percent': '2.5'}])
        draft.refresh_from_db()
        sent.refresh_from_db()
        self.assertEqual(draft.extra_taxes, [{'name': 'Taxe communale', 'percent': '2.5'}])
        self.assertEqual(draft.total_ttc, Decimal('103500.00'))
        self.assertEqual(sent.extra_taxes, [])
        self.assertEqual(sent.total_ttc, Decimal('101000.00'))

        self._set([{'name': 'TPS', 'percent': '18'}])  # CSS et taxe communale retirées
        draft.refresh_from_db()
        self.assertEqual(draft.extra_taxes, [])
        self.assertEqual(draft.css_rate, Decimal('0'))
        self.assertEqual(draft.total_ttc, Decimal('100000.00'))


class DraftInvoiceAndCloneTaxesTests(DraftQuoteTaxesTests):
    def test_draft_invoice_follows_list_and_validated_does_not(self):
        from finance.models import Invoice
        draft = Invoice.objects.create(client_name='D', amount_ht=Decimal('100000'), vat_rate=Decimal('0.18'), css_rate=Decimal('0.01'))
        # Facture validée sous l'ancien régime (TPS ajoutée) : inchangée.
        done = Invoice.objects.create(client_name='V', amount_ht=Decimal('100000'), vat_rate=Decimal('0.18'), css_rate=Decimal('0.01'),
                                      status=Invoice.Status.VALIDEE, tps_retenue=False)
        self._set([{'name': 'TPS', 'percent': '18'}, {'name': 'Taxe X', 'percent': '2'}])
        draft.refresh_from_db()
        done.refresh_from_db()
        self.assertEqual([t['name'] for t in draft.extra_taxes], ['Taxe X'])
        self.assertEqual(draft.css_rate, Decimal('0'))
        self.assertEqual(draft.amount_ttc, Decimal('102000.00'))
        self.assertEqual(draft.net_to_pay, Decimal('83640.00'))  # 102 000 − TPS 18 %
        self.assertEqual(done.amount_ttc, Decimal('119000.00'))

    def test_new_version_of_sent_quote_takes_current_taxes(self):
        sent = self._quote()
        Quote.objects.filter(pk=sent.pk).update(status=Quote.Status.ENVOYE)
        self._set([{'name': 'TPS', 'percent': '18'}, {'name': 'Taxe X', 'percent': '2'}])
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
        self.assertEqual(clone.total_ttc, Decimal('102000.00'))


class StaleDraftAndDiscountTests(DraftQuoteTaxesTests):
    def test_stale_draft_is_realigned_when_listed(self):
        from core.constants import ROLE_SUPER_ADMIN
        stale = self._quote()
        # Brouillon créé avec d'anciennes taxes (avant un changement).
        Quote.objects.filter(pk=stale.pk).update(vat_rate=Decimal('0.15'), total_ttc=Decimal('1'))
        admin = User.objects.create(email='sa-stale@x.dev')
        admin.roles.add(Role.objects.get_or_create(name=ROLE_SUPER_ADMIN)[0])
        api = APIClient()
        api.force_authenticate(user=admin)
        body = api.get(f'/api/v1/marketing/quotes/{stale.pk}/').json()
        self.assertEqual(Decimal(body['vat_rate']), Decimal('0.18'))
        self.assertEqual(Decimal(body['total_ttc']), Decimal('101000.00'))

    def test_discount_only_update_recalculates_ttc(self):
        from core.constants import ROLE_SUPER_ADMIN
        quote = self._quote()
        admin = User.objects.create(email='sa-disc@x.dev')
        admin.roles.add(Role.objects.get_or_create(name=ROLE_SUPER_ADMIN)[0])
        api = APIClient()
        api.force_authenticate(user=admin)
        res = api.patch(f'/api/v1/marketing/quotes/{quote.pk}/', {'discount_amount': '10000'}, format='json')
        self.assertEqual(res.status_code, 200, res.content)
        self.assertEqual(Decimal(res.json()['total_ht']), Decimal('90000.00'))
        self.assertEqual(Decimal(res.json()['total_ttc']), Decimal('90900.00'))
