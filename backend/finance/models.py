import uuid
from decimal import Decimal

from django.contrib.contenttypes.fields import GenericRelation
from django.db import models
from django.utils import timezone

from core.models import Department, LoggedModel, User
from projects.models import Project

# Default VAT rate — peut être modifié dynamiquement via FinanceSettings.
# Placeholder: 18% (OHADA/CEMAC), mais doit être confirmé pour juridiction
# réelle de Soken's Digital. Ce constant sert de fallback si la base est vide.
DEFAULT_VAT_RATE = Decimal('0.18')
# Contribution Spéciale de Solidarité (Gabon) : 1 % du montant HT.
DEFAULT_CSS_RATE = Decimal('0.01')
# Bornes de sécurité des taux (paramétrables à l'intérieur de ces limites).
MAX_VAT_RATE = Decimal('1')
MAX_CSS_RATE = Decimal('0.2')


class DisbursementRequest(LoggedModel):
    """Process comptable et financier (document officiel, section
    "Demande de décaissement") : circuit fixe à deux étapes, quel que soit
    le montant — "la demande doit être examinée successivement : par la
    Responsable Comptable et Financière ; puis validée ou refusée par le
    gérant."

    Remplace un système à trois paliers indexés sur le montant
    (Comptable seul <10k, Comptable 10-50k, Super-Admin >50k)
    qui contredisait ce document : celui-ci ne prévoit aucun seuil, RCF
    puis Gérant systématiquement.

    Pas de rôle "RCF"/"Gérant" dédié dans core.constants — même
    convention que procurement.views.IsManagerOrAdmin (déjà en place
    avant ce changement) : Comptable tiennent
    lieu de RCF, Super-Admin tient lieu de Gérant.

    Le Chef de Projet initie ; le Comptable marque EXECUTE une fois les
    fonds réellement sortis (`execute`, inchangé)."""

    class Status(models.TextChoices):
        EN_ATTENTE_RCF = 'EN_ATTENTE_RCF', 'En attente RCF'
        EN_ATTENTE_GERANT = 'EN_ATTENTE_GERANT', 'En attente Gérant'
        APPROUVE = 'APPROUVE', 'Approuvé'
        REJETE = 'REJETE', 'Rejeté'
        EXECUTE = 'EXECUTE', 'Exécuté'

    PENDING_STATUSES = (Status.EN_ATTENTE_RCF, Status.EN_ATTENTE_GERANT)

    # Référence lisible (BES-2026-0001), attribuée à l'enregistrement —
    # l'id UUID reste la clé technique.
    reference = models.CharField(max_length=20, unique=True, null=True, blank=True, editable=False)
    request_date = models.DateField(default=timezone.localdate)
    project = models.ForeignKey(Project, on_delete=models.SET_NULL, null=True, blank=True, related_name='disbursement_requests')
    requested_by = models.ForeignKey(User, on_delete=models.SET_NULL, null=True, blank=True, related_name='disbursement_requests')
    # Département demandeur (celui du demandeur au moment de la demande) :
    # chaque département exprime ses besoins depuis sa propre interface ;
    # Finance & Comptabilité les voit tous (interface Décaissements).
    department = models.ForeignKey(
        Department, on_delete=models.SET_NULL, null=True, blank=True, related_name='disbursement_requests',
    )
    # Somme des lignes quand il y en a (formulaire « Exprimer un besoin ») ;
    # saisi directement pour les demandes sans ligne (auto-créées depuis un
    # devis fournisseur validé, procurement.tasks).
    amount = models.DecimalField(max_digits=12, decimal_places=2)
    # Nom du bénéficiaire, toujours renseigné (lu tel quel par la trésorerie,
    # la recherche et les achats) ; beneficiary_user le complète quand le
    # bénéficiaire est un collaborateur choisi dans la liste.
    beneficiary = models.CharField(max_length=255)
    beneficiary_user = models.ForeignKey(
        User, on_delete=models.SET_NULL, null=True, blank=True, related_name='beneficiary_disbursements',
    )
    reason = models.TextField(blank=True)
    status = models.CharField(max_length=20, choices=Status.choices, default=Status.EN_ATTENTE_RCF)
    rejection_reason = models.TextField(blank=True)

    # RCF : première étape. Renseigné qu'elle transmette au gérant ou
    # rejette directement — dans les deux cas, c'est elle qui a statué.
    rcf_decided_by = models.ForeignKey(User, on_delete=models.SET_NULL, null=True, blank=True, related_name='rcf_decided_disbursements')
    rcf_decided_at = models.DateTimeField(null=True, blank=True)
    # Signatures manuscrites (PNG) apposées à l'approbation, reprises sur le
    # bon de demande PDF : Comptable puis Gérant.
    rcf_signature_url = models.URLField(max_length=1000, blank=True)
    # Signataires en poste au moment de la demande : seuls eux peuvent
    # signer leur palier (aucune substitution, pas même un Super-Admin).
    assigned_rcf = models.ForeignKey(User, on_delete=models.SET_NULL, null=True, blank=True, related_name='assigned_rcf_disbursements')
    assigned_gerant = models.ForeignKey(User, on_delete=models.SET_NULL, null=True, blank=True, related_name='assigned_gerant_disbursements')
    gerant_signature_url = models.URLField(max_length=1000, blank=True)

    # Gérant : décision finale, seulement atteinte si la RCF a transmis.
    decided_by = models.ForeignKey(User, on_delete=models.SET_NULL, null=True, blank=True, related_name='decided_disbursements')
    decided_at = models.DateTimeField(null=True, blank=True)

    executed_by = models.ForeignKey(User, on_delete=models.SET_NULL, null=True, blank=True, related_name='executed_disbursements')
    executed_at = models.DateTimeField(null=True, blank=True)

    class Meta(LoggedModel.Meta):
        ordering = ['-created_at']
        indexes = LoggedModel.Meta.indexes + [
            models.Index(fields=['status']),
            models.Index(fields=['project']),
        ]

    def __str__(self):
        return f'{self.reference or self.beneficiary} — {self.amount} ({self.status})'

    def clean(self):
        super().clean()
        from django.core.exceptions import ValidationError
        if self.amount is not None and self.amount <= 0:
            raise ValidationError({'amount': 'Le montant doit être positif.'})

    def save(self, *args, **kwargs):
        if not self.reference:
            self.reference = self._next_reference()
        super().save(*args, **kwargs)

    def _next_reference(self):
        """BES-<année>-<n° sur 4 chiffres>, numérotation reprise à 1 chaque
        année. La contrainte d'unicité protège contre deux créations
        simultanées (la seconde échoue plutôt que de dupliquer)."""
        year = (self.request_date or timezone.localdate()).year
        prefix = f'BES-{year}-'
        last = (
            DisbursementRequest.objects.filter(reference__startswith=prefix)
            .order_by('-reference').values_list('reference', flat=True).first()
        )
        number = int(last.rsplit('-', 1)[1]) + 1 if last else 1
        return f'{prefix}{number:04d}'


class DisbursementLine(LoggedModel):
    """Ligne d'un besoin : intitulé, unités, prix unitaire."""
    request = models.ForeignKey(DisbursementRequest, on_delete=models.CASCADE, related_name='lines')
    label = models.CharField(max_length=255)
    quantity = models.DecimalField(max_digits=12, decimal_places=2)
    unit_price = models.DecimalField(max_digits=12, decimal_places=2)
    order = models.PositiveSmallIntegerField(default=0)

    class Meta(LoggedModel.Meta):
        ordering = ['order', 'created_at']

    @property
    def total(self):
        return (self.quantity * self.unit_price).quantize(Decimal('0.01'))

    def __str__(self):
        return f'{self.label} ({self.request})'


class DisbursementQuote(LoggedModel):
    """Devis joint à un besoin — bucket privé, même principe que
    projects.ProjectDocument : on garde le CHEMIN, resigné à chaque lecture."""
    request = models.ForeignKey(DisbursementRequest, on_delete=models.CASCADE, related_name='quotes')
    storage_path = models.CharField(max_length=500)
    original_filename = models.CharField(max_length=255)
    uploaded_by = models.ForeignKey(User, on_delete=models.SET_NULL, null=True, related_name='+')

    class Meta(LoggedModel.Meta):
        ordering = ['created_at']

    def __str__(self):
        return f'{self.original_filename} ({self.request})'


class AccountingPeriod(LoggedModel):
    """§4.1 "Clôture comptable": Comptable + Super-Admin only.
    Gates Grand Livre writes (§4.2 "à condition que la période financière
    soit ouverte") — a locked period's JournalEntry rows become read-only."""

    class Status(models.TextChoices):
        OUVERTE = 'OUVERTE', 'Ouverte'
        CLOTUREE = 'CLOTUREE', 'Clôturée'

    label = models.CharField(max_length=20, unique=True, help_text='Ex: 2026-07')
    start_date = models.DateField()
    end_date = models.DateField()
    status = models.CharField(max_length=10, choices=Status.choices, default=Status.OUVERTE)
    closed_by = models.ForeignKey(User, on_delete=models.SET_NULL, null=True, blank=True, related_name='closed_periods')
    closed_at = models.DateTimeField(null=True, blank=True)

    class Meta(LoggedModel.Meta):
        ordering = ['-start_date']
        indexes = LoggedModel.Meta.indexes + [models.Index(fields=['status'])]

    def __str__(self):
        return self.label

    def clean(self):
        super().clean()
        from django.core.exceptions import ValidationError
        if self.start_date and self.end_date and self.end_date < self.start_date:
            raise ValidationError({'end_date': 'La date de fin doit être postérieure à la date de début.'})


class Account(LoggedModel):
    """Simplified chart of accounts (plan comptable) — just enough
    structure (code + class) to post balanced journal entries and compute
    TPS collectée/déductible. Not a full OHADA/PCG plan comptable."""

    class AccountClass(models.TextChoices):
        ACTIF = 'ACTIF', 'Actif'
        PASSIF = 'PASSIF', 'Passif'
        CHARGE = 'CHARGE', 'Charge'
        PRODUIT = 'PRODUIT', 'Produit'
        TPS = 'TPS', 'TPS'

    code = models.CharField(max_length=20, unique=True)
    name = models.CharField(max_length=255)
    account_class = models.CharField(max_length=10, choices=AccountClass.choices)

    class Meta(LoggedModel.Meta):
        ordering = ['code']
        indexes = LoggedModel.Meta.indexes + [models.Index(fields=['code'])]

    def __str__(self):
        return f'{self.code} — {self.name}'


class JournalEntry(LoggedModel):
    """Grand Livre (§4.2): a balanced group of TransactionLine rows. Balance
    (sum(debit) == sum(credit)) is enforced in the serializer at creation
    time, not per-line, since it's only meaningful across the whole entry."""

    class JournalCode(models.TextChoices):
        VENTES = 'VE', 'Ventes'
        ACHATS = 'AC', 'Achats'
        BANQUE = 'BQ', 'Banque'
        OPERATIONS_DIVERSES = 'OD', 'Opérations diverses'

    # Nullable : supprimer une période conserve ses écritures (« sans
    # période »), rattachées de nouveau à la prochaine période créée qui
    # couvre leur date (AccountingPeriodViewSet.perform_create).
    period = models.ForeignKey(AccountingPeriod, on_delete=models.SET_NULL, null=True, blank=True, related_name='entries')
    journal_code = models.CharField(max_length=2, choices=JournalCode.choices)
    date = models.DateField(default=timezone.now)
    label = models.CharField(max_length=255)
    created_by = models.ForeignKey(User, on_delete=models.SET_NULL, null=True, blank=True, related_name='journal_entries')
    # Set when this entry was auto-generated by Invoice validation rather
    # than typed directly into the Grand Livre — informational only.
    source_invoice = models.ForeignKey('finance.Invoice', on_delete=models.SET_NULL, null=True, blank=True, related_name='journal_entries')

    class Meta(LoggedModel.Meta):
        ordering = ['-date', '-created_at']
        indexes = LoggedModel.Meta.indexes + [
            models.Index(fields=['period']),
            models.Index(fields=['journal_code']),
        ]

    def __str__(self):
        return f'{self.journal_code} — {self.label}'

    @property
    def is_locked(self):
        return bool(self.period_id) and self.period.status == AccountingPeriod.Status.CLOTUREE


class TransactionLine(LoggedModel):
    entry = models.ForeignKey(JournalEntry, on_delete=models.CASCADE, related_name='lines')
    account = models.ForeignKey(Account, on_delete=models.PROTECT, related_name='lines')
    label = models.CharField(max_length=255, blank=True)
    debit = models.DecimalField(max_digits=12, decimal_places=2, default=Decimal('0'))
    credit = models.DecimalField(max_digits=12, decimal_places=2, default=Decimal('0'))
    # Set once matched to a BankTransaction during rapprochement bancaire —
    # shared between the two matched rows, not a foreign key, since a bank
    # transaction can in principle net multiple lines (simplified 1:1 here).
    lettrage_code = models.CharField(max_length=40, blank=True)

    class Meta(LoggedModel.Meta):
        indexes = LoggedModel.Meta.indexes + [models.Index(fields=['account'])]

    def __str__(self):
        return f'{self.account.code} D{self.debit}/C{self.credit}'

    def clean(self):
        super().clean()
        from django.core.exceptions import ValidationError
        if self.debit and self.credit:
            raise ValidationError('Une ligne ne peut être à la fois débitrice et créditrice.')


class Invoice(LoggedModel):
    """§4.2 "Facturation": Comptable validates + triggers the regularization
    entry automatically (`validate` action creates a balanced JournalEntry:
    debit client (411) for total TTC, credit sales (706) for HT, credit VAT
    collectée (4457) for the VAT amount)."""

    class Status(models.TextChoices):
        BROUILLON = 'BROUILLON', 'Brouillon'
        VALIDEE = 'VALIDEE', 'Validée'

    invoice_number = models.CharField(max_length=20, unique=True, editable=False)
    # Client link (nullable pour backward compat legacy client_name). Si client
    # est renseigné, utiliser client.company_name; sinon client_name texte libre.
    client = models.ForeignKey(
        'administration.Client', on_delete=models.SET_NULL, null=True, blank=True, related_name='invoices',
    )
    client_name = models.CharField(max_length=255, blank=True, help_text='Utilisé si pas de client FK (legacy)')
    # Cahier des charges §4.7 "Conversion — devis -> facture en un clic".
    # Nullable: invoices created directly (not from a quote) stay valid.
    quote = models.ForeignKey(
        'marketing.Quote', on_delete=models.SET_NULL, null=True, blank=True, related_name='invoices',
    )
    issue_date = models.DateField(default=timezone.now)
    due_date = models.DateField(null=True, blank=True)
    amount_ht = models.DecimalField(max_digits=12, decimal_places=2)
    vat_rate = models.DecimalField(max_digits=4, decimal_places=3, default=DEFAULT_VAT_RATE)
    # TTC = HT + TPS + CSS. Montants de TPS et de CSS conservés tels
    # qu'émis (facture, écriture comptable et QR code fiscal concordent).
    vat_amount = models.DecimalField(max_digits=12, decimal_places=2, default=Decimal('0'), editable=False)
    css_rate = models.DecimalField(max_digits=4, decimal_places=3, default=DEFAULT_CSS_RATE)
    css_amount = models.DecimalField(max_digits=12, decimal_places=2, default=Decimal('0'), editable=False)
    # Autres taxes, en plus de la TPS et de la CSS : [{name, percent, amount}]
    # — percent en % (2.5 = 2,5 %), amount calculé à l'enregistrement sur le
    # HT. Copiées des paramètres Finance à l'émission, puis figées.
    extra_taxes = models.JSONField(default=list, blank=True)
    amount_ttc = models.DecimalField(max_digits=12, decimal_places=2, editable=False)
    # TPS retenue à la source par le client (régime en vigueur) : calculée sur
    # le MTTC (HT + CSS), déclarée et reversée par le client, et déduite du
    # montant qu'il verse. False : ancien régime (TPS ajoutée au TTC), gardé
    # pour les factures validées avant ce changement.
    tps_retenue = models.BooleanField(default=True)
    # Client soumis à la retenue de TPS (fiche client, ou devis d'origine).
    tps_subject = models.BooleanField(default=True)
    # Ce que le client verse réellement : MTTC − TPS retenue (ou TTC).
    net_to_pay = models.DecimalField(max_digits=12, decimal_places=2, default=Decimal('0'), editable=False)
    status = models.CharField(max_length=10, choices=Status.choices, default=Status.BROUILLON)
    # Lignes du document : [{description, quantity, unit_price, note}] — note
    # facultative affichée sous le prix (« soit 20 % du montant total » pour
    # une ligne d'acompte). Quand il y en
    # a, amount_ht en est la somme (voir save) ; une facture sans ligne (ancien
    # format, saisie d'un montant global) garde son amount_ht tel quel.
    lines = models.JSONField(default=list, blank=True)
    # Réduction accordée sur la facture (HT), avec son motif : les lignes
    # restent celles du devis, la réduction apparaît à part sur le document
    # pour garder la trace de l'écart avec le devis.
    discount_amount = models.DecimalField(max_digits=12, decimal_places=2, default=Decimal('0'))
    discount_reason = models.CharField(max_length=255, blank=True)
    # Couleur du bandeau et des titres du document, comme pour les devis.
    document_color = models.CharField(max_length=7, default='#123f91')
    created_by = models.ForeignKey(User, on_delete=models.SET_NULL, null=True, blank=True, related_name='invoices')
    validated_by = models.ForeignKey(User, on_delete=models.SET_NULL, null=True, blank=True, related_name='validated_invoices')
    validated_at = models.DateTimeField(null=True, blank=True)

    class Meta(LoggedModel.Meta):
        ordering = ['-issue_date', '-created_at']
        indexes = LoggedModel.Meta.indexes + [models.Index(fields=['status'])]

    def __str__(self):
        return self.invoice_number

    def lines_total(self) -> Decimal:
        total = Decimal('0')
        for line in self.lines or []:
            qty = Decimal(str(line.get('quantity') or 0))
            price = Decimal(str(line.get('unit_price') or 0))
            total += qty * price
        return total.quantize(Decimal('0.01'))

    @property
    def amount_paid(self) -> Decimal:
        """Versements reçus ou enregistrés en comptabilité (pas ceux en attente)."""
        # Liste : agrégat SQL déjà calculé par InvoiceViewSet.get_queryset.
        if 'paid_total' in self.__dict__:
            return self.__dict__['paid_total'] or Decimal('0')
        paid = self.payments.filter(
            status__in=[Payment.Status.RECU, Payment.Status.ENREGISTRE],
        ).aggregate(total=models.Sum('amount'))['total']
        return paid or Decimal('0')

    def save(self, *args, **kwargs):
        if not self.invoice_number:
            year = timezone.now().year
            last = Invoice.objects.filter(invoice_number__startswith=f'FAC-{year}-').order_by('-invoice_number').first()
            seq = int(last.invoice_number.split('-')[2]) + 1 if last else 1
            self.invoice_number = f'FAC-{year}-{seq:05d}'
        if self.lines:
            self.amount_ht = self.lines_total() - (self.discount_amount or Decimal('0'))
        cents = Decimal('0.01')
        self.css_amount = (self.amount_ht * (self.css_rate or 0)).quantize(cents)
        extra_total = Decimal('0')
        for tax in self.extra_taxes or []:
            amount = (self.amount_ht * Decimal(str(tax.get('percent') or 0)) / 100).quantize(cents)
            tax['amount'] = str(amount)
            extra_total += amount
        if self.tps_retenue:
            # MTTC = HT + CSS (+ autres taxes) ; la TPS est calculée sur le
            # MTTC et retenue par le client : net à payer = MTTC − TPS.
            self.amount_ttc = (self.amount_ht + self.css_amount + extra_total).quantize(cents)
            rate = (self.vat_rate or 0) if self.tps_subject else 0
            self.vat_amount = (self.amount_ttc * rate).quantize(cents)
            self.net_to_pay = self.amount_ttc - self.vat_amount
        else:
            # Ancien régime (factures validées avant le passage à la retenue) :
            # TPS ajoutée au HT, le client paie le TTC.
            self.vat_amount = (self.amount_ht * (self.vat_rate or 0)).quantize(cents)
            self.amount_ttc = (self.amount_ht + self.vat_amount + self.css_amount + extra_total).quantize(cents)
            self.net_to_pay = self.amount_ttc
        super().save(*args, **kwargs)

    @property
    def amount_due(self) -> Decimal:
        """Reste à encaisser : net à payer moins les versements reçus."""
        return max(self.net_to_pay - self.amount_paid, Decimal('0'))


class BankStatementImport(LoggedModel):
    """§4.2 "Rapprochement Bancaire": metadata for one CSV import batch.
    The CSV itself isn't stored (no file storage backend configured yet) —
    only the parsed rows it produced (BankTransaction), same reasoning as
    other simplifications flagged in docs/backend-specifications.md."""

    filename = models.CharField(max_length=255)
    imported_by = models.ForeignKey(User, on_delete=models.SET_NULL, null=True, blank=True, related_name='bank_imports')

    class Meta(LoggedModel.Meta):
        ordering = ['-created_at']

    def __str__(self):
        return f'{self.filename} ({self.created_at:%Y-%m-%d})'


class BankTransaction(LoggedModel):
    class Status(models.TextChoices):
        NON_LETTRE = 'NON_LETTRE', 'Non lettré'
        LETTRE = 'LETTRE', 'Lettré'

    statement_import = models.ForeignKey(BankStatementImport, on_delete=models.CASCADE, related_name='transactions')
    date = models.DateField()
    label = models.CharField(max_length=255)
    amount = models.DecimalField(max_digits=12, decimal_places=2)
    matched_line = models.OneToOneField(TransactionLine, on_delete=models.SET_NULL, null=True, blank=True, related_name='matched_bank_transaction')
    status = models.CharField(max_length=12, choices=Status.choices, default=Status.NON_LETTRE)

    class Meta(LoggedModel.Meta):
        ordering = ['-date']
        indexes = LoggedModel.Meta.indexes + [models.Index(fields=['status'])]

    def __str__(self):
        return f'{self.label} — {self.amount}'


class TaxDeclaration(LoggedModel):
    """§4.1 "Gouvernance fiscale" (Comptable signs/validates) +
    §4.2 "Fiscalité" (Comptable generates the BROUILLON and exports the
    FEC). `collected_vat`/`deductible_vat` are computed from TransactionLine
    rows posted to the TPS-class accounts within the period, not typed by
    hand."""

    class Status(models.TextChoices):
        BROUILLON = 'BROUILLON', 'Brouillon'
        VALIDEE = 'VALIDEE', 'Validée'

    period = models.OneToOneField(AccountingPeriod, on_delete=models.CASCADE, related_name='tax_declaration')
    status = models.CharField(max_length=10, choices=Status.choices, default=Status.BROUILLON)
    collected_vat = models.DecimalField(max_digits=12, decimal_places=2, default=Decimal('0'))
    deductible_vat = models.DecimalField(max_digits=12, decimal_places=2, default=Decimal('0'))
    net_vat = models.DecimalField(max_digits=12, decimal_places=2, default=Decimal('0'))
    generated_by = models.ForeignKey(User, on_delete=models.SET_NULL, null=True, blank=True, related_name='generated_tax_declarations')
    validated_by = models.ForeignKey(User, on_delete=models.SET_NULL, null=True, blank=True, related_name='validated_tax_declarations')
    validated_at = models.DateTimeField(null=True, blank=True)

    class Meta(LoggedModel.Meta):
        ordering = ['-created_at']

    def __str__(self):
        return f'TPS {self.period.label} ({self.status})'


class Payment(LoggedModel):
    """Versement partiel d'une facture — workflow paiements partiels.

    Étapes: PENDING (en attente réception) → RECEIVED (reçu) → RECORDED (enregistré compta).
    À chaque versement: créer PaymentReceipt (reçu client).
    """

    class Status(models.TextChoices):
        EN_ATTENTE = 'EN_ATTENTE', 'En attente'
        RECU = 'RECU', 'Reçu'
        ENREGISTRE = 'ENREGISTRE', 'Enregistré'

    class PaymentMethod(models.TextChoices):
        CHEQUE = 'CHEQUE', 'Chèque'
        VIREMENT = 'VIREMENT', 'Virement'
        ESPECES = 'ESPECES', 'Espèces'
        CARTE = 'CARTE', 'Carte bancaire'
        AUTRE = 'AUTRE', 'Autre'

    invoice = models.ForeignKey(Invoice, on_delete=models.CASCADE, related_name='payments')

    # PaymentSerializer exposait deja `attachments` et le queryset de la vue
    # le prefetchait, mais la relation inverse n'existait pas : toute lecture
    # d'un versement levait une AttributeError. Les pieces (cheque, bordereau,
    # attestation de virement) sont des DocumentAttachment generiques, d'ou
    # une GenericRelation plutot qu'une FK dediee.
    attachments = GenericRelation(
        'core.DocumentAttachment', content_type_field='content_type',
        object_id_field='object_id', related_query_name='payment',
    )

    amount = models.DecimalField(max_digits=12, decimal_places=2)
    payment_date = models.DateField()
    payment_method = models.CharField(max_length=20, choices=PaymentMethod.choices)
    status = models.CharField(max_length=20, choices=Status.choices, default=Status.EN_ATTENTE)

    # Réception du versement
    received_by = models.ForeignKey(User, on_delete=models.SET_NULL, null=True, blank=True, related_name='received_payments')
    received_at = models.DateTimeField(null=True, blank=True)

    # Notes interne (n°chèque, n°virement, etc.)
    notes = models.TextField(blank=True)

    class Meta(LoggedModel.Meta):
        ordering = ['-payment_date', '-created_at']
        indexes = LoggedModel.Meta.indexes + [
            models.Index(fields=['invoice', 'status']),
            models.Index(fields=['payment_date']),
        ]

    def __str__(self):
        return f'{self.invoice.invoice_number} — {self.amount} ({self.status})'

    def clean(self):
        from django.core.exceptions import ValidationError

        # Vérifier que montant ne dépasse pas facture
        total_existing = self.invoice.payments.exclude(pk=self.pk).aggregate(
            total=models.Sum('amount')
        )['total'] or Decimal('0')

        if total_existing + self.amount > self.invoice.net_to_pay:
            raise ValidationError(
                f'Versement dépasse montant facture. Déjà payé: {total_existing}, '
                f'Versement: {self.amount}, Net à payer: {self.invoice.net_to_pay}'
            )

    @property
    def is_fully_paid(self):
        """Check si facture 100% payée après ce versement."""
        total = self.invoice.payments.filter(status=self.Status.RECU).aggregate(
            total=models.Sum('amount')
        )['total'] or Decimal('0')
        return (total + (self.amount if self.status == self.Status.RECU else Decimal('0'))) >= self.invoice.net_to_pay


class PaymentReceipt(LoggedModel):
    """Reçu de versement — un reçu par Payment.

    Numérotation auto: REC-{année}-{seq:05d}
    """

    payment = models.OneToOneField(Payment, on_delete=models.CASCADE, related_name='receipt')
    receipt_number = models.CharField(max_length=20, unique=True, editable=False)
    issued_by = models.ForeignKey(User, on_delete=models.SET_NULL, null=True, blank=True, related_name='issued_receipts')

    class Meta(LoggedModel.Meta):
        ordering = ['-created_at']

    def __str__(self):
        return self.receipt_number

    def save(self, *args, **kwargs):
        if not self.receipt_number:
            year = timezone.now().year
            count = PaymentReceipt.objects.filter(
                receipt_number__startswith=f'REC-{year}'
            ).count() + 1
            self.receipt_number = f'REC-{year}-{count:05d}'
        super().save(*args, **kwargs)


class FinanceSettings(models.Model):
    """Configuration Finance éditable (singleton pattern — une seule instance).

    TPS, seuils d'approbation, comptes par défaut, etc. édités via Django admin
    par le Comptable."""

    vat_rate = models.DecimalField(
        max_digits=4, decimal_places=3, default=DEFAULT_VAT_RATE,
        help_text='Taux TPS appliqué par défaut aux nouvelles factures (ex: 0.18 = 18%)',
    )
    css_rate = models.DecimalField(
        max_digits=4, decimal_places=3, default=DEFAULT_CSS_RATE,
        help_text='Taux de CSS appliqué par défaut aux nouvelles factures (ex: 0.01 = 1%)',
    )
    default_css_collected_account_code = models.CharField(
        max_length=20, default='4478', blank=True,
        help_text='Code compte CSS collectée (ex: 4478)',
    )
    # Autres taxes des factures, en plus de la TPS et de la CSS :
    # [{name, percent, enabled}] — enabled = appliquée d'office aux
    # nouvelles factures. Comptabilisées au compte ci-dessous.
    extra_taxes = models.JSONField(default=list, blank=True)
    default_other_taxes_account_code = models.CharField(
        max_length=20, default='447', blank=True,
        help_text='Code compte des autres taxes collectées (ex: 447)',
    )

    # Comptes par défaut pour écritures auto (factures, décaissements)
    default_client_account_code = models.CharField(
        max_length=20, default='411', blank=True,
        help_text='Code compte Client (ex: 411 = Clients en France)',
    )
    default_sales_account_code = models.CharField(
        max_length=20, default='706', blank=True,
        help_text='Code compte Prestations (ex: 706 = Prestations de services)',
    )
    default_vat_collected_account_code = models.CharField(
        max_length=20, default='4457', blank=True,
        help_text='Code compte TPS collectée (ex: 4457)',
    )

    # Comptes par défaut — achats/trésorerie (procurement + treasury apps).
    default_purchases_account_code = models.CharField(
        max_length=20, default='601', blank=True,
        help_text='Code compte Achats (ex: 601 = Achats de marchandises)',
    )
    default_vat_deductible_account_code = models.CharField(
        max_length=20, default='4456', blank=True,
        help_text='Code compte TPS déductible (ex: 4456)',
    )
    default_supplier_account_code = models.CharField(
        max_length=20, default='401', blank=True,
        help_text='Code compte Fournisseurs (ex: 401)',
    )
    default_cash_account_code = models.CharField(
        max_length=20, default='530', blank=True,
        help_text='Code compte Caisse physique (ex: 530)',
    )
    default_bank_account_code = models.CharField(
        max_length=20, default='512', blank=True,
        help_text='Code compte Banque (ex: 512)',
    )
    default_capital_account_code = models.CharField(
        max_length=20, default='101', blank=True,
        help_text='Code compte Capital social (ex: 101)',
    )

    updated_at = models.DateTimeField(auto_now=True)

    class Meta:
        verbose_name_plural = 'Finance Settings'

    def __str__(self):
        return 'Finance Settings (Global)'

    @classmethod
    def load(cls):
        """Get or create singleton instance."""
        obj, _ = cls.objects.get_or_create(pk=1)
        return obj

    def save(self, *args, **kwargs):
        """Enforce singleton: always id=1."""
        self.pk = 1
        super().save(*args, **kwargs)



class MonthlyCharge(LoggedModel):
    """Charge de fonctionnement (loyer, salaires, électricité…) saisie par la
    comptabilité, pour l'analytique : ponctuelle (un mois) ou récurrente
    (chaque mois depuis `month`, jusqu'à `end_month` inclus si renseigné)."""

    class Category(models.TextChoices):
        LOYER = 'LOYER', 'Loyer et charges locatives'
        SALAIRES = 'SALAIRES', 'Salaires et charges sociales'
        ENERGIE = 'ENERGIE', 'Électricité et eau'
        TELECOM = 'TELECOM', 'Internet et téléphone'
        LOGICIELS = 'LOGICIELS', 'Logiciels et abonnements'
        TRANSPORT = 'TRANSPORT', 'Transport et déplacements'
        FOURNITURES = 'FOURNITURES', 'Fournitures et petit matériel'
        IMPOTS = 'IMPOTS', 'Impôts et taxes'
        AUTRE = 'AUTRE', 'Autre'

    label = models.CharField(max_length=150)
    category = models.CharField(max_length=20, choices=Category.choices, default=Category.AUTRE)
    amount = models.DecimalField(max_digits=12, decimal_places=2)
    # Premier jour du mois concerné (ou du premier mois pour une charge récurrente).
    month = models.DateField()
    recurring = models.BooleanField(default=False)
    end_month = models.DateField(null=True, blank=True)
    notes = models.TextField(blank=True)
    created_by = models.ForeignKey(User, on_delete=models.SET_NULL, null=True, blank=True, related_name='monthly_charges')

    class Meta(LoggedModel.Meta):
        ordering = ['-month', 'label']

    def __str__(self):
        return f'{self.label} ({self.month:%m/%Y})'

    def save(self, *args, **kwargs):
        self.month = self.month.replace(day=1)
        if self.end_month:
            self.end_month = self.end_month.replace(day=1)
        super().save(*args, **kwargs)
