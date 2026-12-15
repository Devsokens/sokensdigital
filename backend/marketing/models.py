import secrets
import uuid
from decimal import Decimal

from django.db import models
from django.utils import timezone
from django.utils.text import slugify
from django_cryptography.fields import encrypt

from core.models import LoggedModel, User
from marketing import contract_document as contract_defaults

# Placeholder — no confirmed VAT rate for Soken's Digital's jurisdiction
# anywhere in the specs gathered so far. 18% is the common OHADA/CEMAC
# baseline; replace with a real configured rate (or a per-Quote override)
# once Finance/Comptabilité confirms it.
DEFAULT_VAT_RATE = Decimal('0.18')
# Contribution Spéciale de Solidarité : taux par défaut ; le taux en vigueur
# se règle dans les paramètres (finance.FinanceSettings.css_rate).
DEFAULT_CSS_RATE = Decimal('0.01')


def current_css_rate() -> Decimal:
    """Taux de CSS en vigueur (paramètres Finance, partagés devis/factures/contrats)."""
    from finance.models import FinanceSettings
    return FinanceSettings.load().css_rate


def current_vat_rate() -> Decimal:
    """Taux de TPS en vigueur (mêmes paramètres)."""
    from finance.models import FinanceSettings
    return FinanceSettings.load().vat_rate


class LeadReferenceSequence(models.Model):
    """Dernier numéro de référence attribué, par année.

    Un compteur persistant, et non le maximum des références en base, pour
    deux raisons que les tests ont mises au jour :

    - **Une suppression ne doit pas faire reculer le compteur.** Sinon la
      demande suivante reprend une référence déjà envoyée par e-mail à
      quelqu'un d'autre, et deux clients citent le même numéro.
    - **Deux soumissions simultanées liraient le même maximum**, produiraient
      la même référence, et l'une des deux échouerait sur la contrainte
      d'unicité — un formulaire public en erreur pour cause de concurrence.
      `select_for_update` sérialise l'attribution.
    """

    year = models.PositiveIntegerField(primary_key=True)
    last_value = models.PositiveIntegerField(default=0)

    @classmethod
    def next_value(cls, year: int) -> int:
        from django.db import transaction

        with transaction.atomic():
            row, _ = cls.objects.select_for_update().get_or_create(year=year)
            row.last_value += 1
            row.save(update_fields=['last_value'])
            return row.last_value


class Lead(LoggedModel):
    class Source(models.TextChoices):
        FORMULAIRE_CONTACT = 'FORMULAIRE_CONTACT', 'Formulaire de contact'
        FORMULAIRE_DEVIS = 'FORMULAIRE_DEVIS', 'Formulaire de devis'
        APPEL_ENTRANT = 'APPEL_ENTRANT', 'Appel entrant'
        SITE_WEB = 'SITE_WEB', 'Site web'
        EVENEMENT = 'EVENEMENT', 'Événement'
        # Lead généré automatiquement quand un client est créé directement
        # dans le CRM (voir marketing.conversion) — pas une demande entrante.
        CREATION_CLIENT = 'CREATION_CLIENT', 'Client créé directement'

    class Status(models.TextChoices):
        NOUVEAU = 'NOUVEAU', 'Nouveau'
        QUALIFIE = 'QUALIFIE', 'Qualifié'
        PROPOSITION_EN_COURS = 'PROPOSITION_EN_COURS', 'Proposition en cours'
        PERDU = 'PERDU', 'Perdu'
        CONVERTI = 'CONVERTI', 'Converti'

    class WorkflowStage(models.TextChoices):
        """Parcours d'une demande entre Marketing et Technique.

        Distinct de `status`, qui est le pipeline commercial : une demande
        peut être « qualifiée » commercialement tout en étant encore chez
        Technique pour analyse. Mélanger les deux obligerait chaque
        département à lire les étapes de l'autre.
        """

        SOUMIS = 'SOUMIS', 'Soumis'
        CHEZ_TECHNIQUE = 'CHEZ_TECHNIQUE', 'En analyse technique'
        CDC_PRET = 'CDC_PRET', 'Cahier des charges prêt'
        SOUMIS_CLIENT = 'SOUMIS_CLIENT', 'Soumis au client'
        VALIDE_CLIENT = 'VALIDE_CLIENT', 'Validé par le client'
        EN_DEVELOPPEMENT = 'EN_DEVELOPPEMENT', 'En développement'

    # Client CRM issu de ce lead. Renseigné automatiquement quand le lead
    # passe en CONVERTI, ou dès la création pour le lead généré par un
    # client créé directement — voir marketing.conversion.
    client = models.ForeignKey(
        'administration.Client', on_delete=models.SET_NULL, null=True, blank=True,
        related_name='leads',
    )
    # Lead généré par la création directe d'un client : pas une demande de
    # projet, donc exclu des « projets soumis ». Distinct de `source`, que
    # le formulaire client laisse choisir (bouche-à-oreille, événement…).
    created_from_client = models.BooleanField(default=False)
    first_name = models.CharField(max_length=255)
    last_name = models.CharField(max_length=255)
    company_name = models.CharField(max_length=255, blank=True)
    email = models.EmailField(db_index=True)
    phone = models.CharField(max_length=50, blank=True)
    source = models.CharField(max_length=30, choices=Source.choices)
    message = models.TextField(blank=True)
    status = models.CharField(max_length=25, choices=Status.choices, default=Status.NOUVEAU)
    assigned_to = models.ForeignKey(User, on_delete=models.SET_NULL, null=True, blank=True, related_name='assigned_leads')
    qualification_score = models.PositiveSmallIntegerField(default=0)
    # Not in the original spec's Lead field list — added to make the
    # "pipeline commercial pondéré" dashboard calc
    # (docs/backend-specifications.md §7.5) possible at all. Without an
    # estimated deal value there is nothing to weight; `Quote.total_ht`
    # would be the more precise source once Quote exists, but Quote isn't
    # built yet (§7.2, ⏳).
    estimated_value = models.DecimalField(max_digits=12, decimal_places=2, null=True, blank=True)

    # Suivi public. La référence est ce que le client note et cite ; le jeton
    # est ce qui ouvre la page de suivi depuis le lien de son e-mail.
    #
    # Les deux existent parce qu'ils ne servent pas à la même chose : une
    # référence lisible se dicte au téléphone mais se devine (SKN-2026-0002
    # suit SKN-2026-0001), un jeton ne se devine pas mais ne se dicte pas.
    # La consultation par référence exige donc aussi l'e-mail du demandeur,
    # et le lien direct porte le jeton.
    # `unique=True` suffit : il crée déjà l'index. Y ajouter `db_index`
    # faisait générer deux fois, dans la même migration, l'index
    # `..._like` que PostgreSQL attache aux colonnes texte indexées —
    # d'où un « relation already exists » au déploiement.
    # Étape du parcours Marketing <-> Technique, et cahier des charges que
    # Technique y attache. La demande reste l'objet unique qui circule : un
    # second modèle « projet soumis » dupliquerait le demandeur, ses
    # coordonnées et sa référence de suivi, avec deux vérités à réconcilier.
    workflow_stage = models.CharField(
        max_length=20, choices=WorkflowStage.choices, default=WorkflowStage.SOUMIS,
    )
    specification = models.ForeignKey(
        'marketing.Specification', on_delete=models.SET_NULL, null=True, blank=True,
        related_name='leads',
    )

    tracking_reference = models.CharField(max_length=20, unique=True, blank=True)
    tracking_token = models.CharField(max_length=64, unique=True, blank=True)

    # Document optionnel joint depuis le formulaire public de démarrage de
    # projet (cahier des charges déjà rédigé par le client, par exemple).
    # URL signée du bucket privé `demandes-projet` — voir
    # core.storage.upload_project_request_document et
    # docs/ROADMAP_TECHNIQUE.md. `attachment_name` garde le nom d'origine
    # pour l'affichage, l'URL elle-même n'étant qu'un chemin en UUID.
    attachment_url = models.URLField(max_length=1000, blank=True, default='')
    attachment_name = models.CharField(max_length=255, blank=True, default='')

    # Motif du rejet — renseigné par quiconque a refusé la demande depuis le
    # parcours (n'importe quel département par lequel elle est passée, voir
    # marketing.workflow_views.RejectLeadView). Le rejet clôture la demande
    # via `status = PERDU` plutôt qu'un nouvel état de workflow_stage : ça
    # réutilise l'exclusion déjà en place des demandes « projets soumis »
    # (SubmittedProjectListView) sans ajouter un état terminal en doublon.
    rejection_reason = models.TextField(blank=True, default='')

    # Contacts rattachés au lead (liste de dicts: {first_name, last_name, email, phone, role})
    contacts = models.JSONField(default=list, blank=True)
    # Documents joints au lead (liste de dicts: {id, name, url, size, uploaded_at})
    documents = models.JSONField(default=list, blank=True)

    class Meta(LoggedModel.Meta):
        ordering = ['-created_at']
        indexes = LoggedModel.Meta.indexes + [
            models.Index(fields=['status']),
            models.Index(fields=['assigned_to']),
            models.Index(fields=['workflow_stage']),
        ]

    def save(self, *args, **kwargs):
        # Générés à la création et jamais réattribués : le client garde sa
        # référence dans sa boîte mail, elle doit rester valable.
        if not self.tracking_token:
            self.tracking_token = secrets.token_urlsafe(32)
        if not self.tracking_reference:
            self.tracking_reference = self._next_reference()
        super().save(*args, **kwargs)

    @staticmethod
    def _next_reference() -> str:
        """SKN-<année>-<compteur à 4 chiffres>, remis à zéro chaque année."""
        year = timezone.now().year
        return f'SKN-{year}-{LeadReferenceSequence.next_value(year):04d}'

    # Étapes présentées au client, dans l'ordre — décision du 13/09/2026 :
    # alignées 1:1 sur WorkflowStage (ce que Marketing/Technique suivent
    # réellement au quotidien, voir marketing.workflow), avec un vocabulaire
    # simplifié pour le grand public plutôt que le jargon interne
    # ("Cahier des charges prêt" → "Proposition en préparation"). Basé sur
    # `status` avant ce changement, ce qui pouvait laisser une demande
    # affichée comme "Nouveau" pendant des semaines alors qu'elle avançait
    # réellement chez Technique — les deux champs sont indépendants (voir
    # WorkflowStage plus haut).
    TRACKING_STEPS = [
        'Demande reçue',
        'Analyse en cours',
        'Proposition en préparation',
        'Proposition envoyée',
        'Proposition validée',
        'Projet en réalisation',
    ]

    # Ordre d'affichage public — même ordre que WorkflowStage.choices, gardé
    # explicite ici plutôt que dérivé dynamiquement : un futur réordonnancement
    # des choices ne doit pas silencieusement dérégler cette liste tournée
    # vers le client.
    _WORKFLOW_STAGE_ORDER = [
        WorkflowStage.SOUMIS,
        WorkflowStage.CHEZ_TECHNIQUE,
        WorkflowStage.CDC_PRET,
        WorkflowStage.SOUMIS_CLIENT,
        WorkflowStage.VALIDE_CLIENT,
        WorkflowStage.EN_DEVELOPPEMENT,
    ]

    @property
    def tracking_step_index(self) -> int:
        try:
            return self._WORKFLOW_STAGE_ORDER.index(self.workflow_stage)
        except ValueError:
            return 0

    @property
    def tracking_state_label(self) -> str:
        # Le rejet (RejectLeadView) clôture via `status`, pas `workflow_stage`
        # — voir marketing.workflow_views.RejectLeadView — donc ce cas prime
        # sur l'étape affichée quelle qu'elle soit.
        if self.status == self.Status.PERDU:
            return 'Demande clôturée'
        if self.workflow_stage == self.WorkflowStage.EN_DEVELOPPEMENT:
            return 'Projet en cours de réalisation'
        # Les libellés de TRACKING_STEPS se lisent déjà comme un état courant
        # ("Analyse en cours", "Proposition envoyée") — pas de suffixe à
        # ajouter, contrairement à l'ancienne liste de noms courts qui en
        # avait besoin ("Soumis" + "en cours").
        return self.TRACKING_STEPS[self.tracking_step_index]

    def __str__(self):
        return f'{self.first_name} {self.last_name} ({self.company_name or "particulier"})'

    def clean(self):
        super().clean()
        if not (0 <= self.qualification_score <= 100):
            from django.core.exceptions import ValidationError
            raise ValidationError({'qualification_score': 'Le score doit être compris entre 0 et 100.'})


class BlogPost(LoggedModel):
    class Status(models.TextChoices):
        BROUILLON = 'BROUILLON', 'Brouillon'
        PUBLIE = 'PUBLIE', 'Publié'

    title = models.CharField(max_length=255)
    slug = models.SlugField(max_length=255, unique=True, blank=True)
    author = models.ForeignKey(User, on_delete=models.SET_NULL, null=True, blank=True, related_name='blog_posts')
    cover_image = models.URLField(max_length=1000, blank=True)
    # Rich text as HTML (Tiptap's editor.getHTML() output) — deliberately
    # simple: title + cover image + formatted content, nothing else.
    content = models.TextField(blank=True)
    status = models.CharField(max_length=10, choices=Status.choices, default=Status.BROUILLON)
    published_at = models.DateTimeField(null=True, blank=True)

    class Meta(LoggedModel.Meta):
        ordering = ['-published_at', '-created_at']
        indexes = LoggedModel.Meta.indexes + [
            models.Index(fields=['status']),
            models.Index(fields=['slug']),
        ]

    def __str__(self):
        return self.title

    def save(self, *args, **kwargs):
        if not self.slug:
            self.slug = slugify(self.title)
        super().save(*args, **kwargs)


class SocialPost(LoggedModel):
    class Platform(models.TextChoices):
        FACEBOOK = 'FACEBOOK', 'Facebook'
        INSTAGRAM = 'INSTAGRAM', 'Instagram'

    class Status(models.TextChoices):
        BROUILLON = 'BROUILLON', 'Brouillon'
        PROGRAMME = 'PROGRAMME', 'Programmé'
        PUBLIE = 'PUBLIE', 'Publié'
        ECHEC = 'ECHEC', 'Échec'
        ANNULE = 'ANNULE', 'Annulé'

    # Reminder windows (hours before scheduled_at) — J-3h/J-2h/J-1h.
    # `reminders_sent` below tracks which windows already notified this
    # post's author, so a periodic check doesn't re-notify on every run.
    # The check itself isn't wired up yet (needs an external scheduler,
    # since Render's free plan runs no worker/cron) — see
    # docs/roadmap for the planned GitHub Actions trigger.
    REMINDER_WINDOWS_HOURS = (3, 2, 1)

    title = models.CharField(max_length=255)
    content = models.TextField()
    image_path = models.URLField(max_length=1000, blank=True)
    additional_images = models.JSONField(default=list)
    platform = models.CharField(max_length=20, choices=Platform.choices)
    scheduled_at = models.DateTimeField(null=True, blank=True)
    status = models.CharField(max_length=10, choices=Status.choices, default=Status.BROUILLON)
    published_at = models.DateTimeField(null=True, blank=True)
    post_url = models.URLField(blank=True)
    author = models.ForeignKey(User, on_delete=models.SET_NULL, null=True, blank=True, related_name='social_posts')
    notes = models.TextField(blank=True)
    tags = models.JSONField(default=list)
    reminders_sent = models.JSONField(default=list, blank=True)

    class Meta(LoggedModel.Meta):
        ordering = ['-created_at']
        indexes = LoggedModel.Meta.indexes + [
            models.Index(fields=['status']),
            models.Index(fields=['platform']),
        ]

    def __str__(self):
        return f'{self.title} ({self.platform})'

    def clean(self):
        super().clean()
        from django.core.exceptions import ValidationError
        if not self.image_path:
            raise ValidationError({'image_path': f'{self.get_platform_display()} nécessite au moins une image.'})


class SocialMediaCredentials(LoggedModel):
    """Singleton (same convention as SiteSettings/QuoteSettings) holding the
    Facebook/Instagram publishing credentials — configured visually from
    Paramètres instead of Render environment variables, so rotating a
    token doesn't require a code deploy. Instagram Business publishing
    goes through the Facebook Graph API using the *same* Page access
    token as Facebook (Meta's API architecture ties an IG Business account
    to its linked Facebook Page), hence one token field for both.

    Tokens are encrypted at rest (django-cryptography, same pattern as
    core.models.User.email/phone) since anyone with DB access should not
    be able to read a live access token in plain text."""

    facebook_page_id = models.CharField(max_length=100, blank=True)
    facebook_access_token = encrypt(models.TextField(blank=True))
    instagram_business_account_id = models.CharField(max_length=100, blank=True)
    updated_by = models.ForeignKey(User, on_delete=models.SET_NULL, null=True, blank=True, related_name='+')
    updated_at = models.DateTimeField(auto_now=True)

    def __str__(self):
        return 'Identifiants réseaux sociaux'

    @classmethod
    def load(cls) -> 'SocialMediaCredentials':
        obj = cls.objects.first()
        return obj if obj is not None else cls.objects.create()

    @property
    def facebook_configured(self) -> bool:
        return bool(self.facebook_page_id and self.facebook_access_token)

    @property
    def instagram_configured(self) -> bool:
        return bool(self.instagram_business_account_id and self.facebook_access_token)


class Quote(LoggedModel):
    class Status(models.TextChoices):
        BROUILLON = 'BROUILLON', 'Brouillon'
        ENVOYE = 'ENVOYE', 'Envoyé'
        ACCEPTE = 'ACCEPTE', 'Accepté'
        REFUSE = 'REFUSE', 'Refusé'

    # `client` (FK -> ClientAccount) omitted — same open question as Lead
    # (docs/backend-specifications.md §13). `client_name` is a plain text
    # stand-in so a quote's PDF/print document always has a recipient name,
    # even without a Lead attached.
    lead = models.ForeignKey(Lead, on_delete=models.SET_NULL, null=True, blank=True, related_name='quotes')
    created_by = models.ForeignKey(User, on_delete=models.SET_NULL, null=True, blank=True, related_name='quotes')
    quote_number = models.CharField(max_length=20, unique=True, editable=False)
    client_name = models.CharField(max_length=255, blank=True)
    # Free-text content for the printable document — deliberately plain
    # (no rich text), reproducing the fixed sections of the reference PDF
    # template: a cover-letter paragraph, the "OBJET :" line, and the
    # devis page's own short "DESCRIPTION :" paragraph.
    intro_message = models.TextField(blank=True)
    subject = models.CharField(max_length=500, blank=True)
    description = models.TextField(blank=True)
    project_duration = models.CharField(max_length=100, blank=True)
    # [{label, percentage}] — copied from QuoteSettings.default_payment_terms
    # when the quote is created, then editable per-quote like everything
    # else while status=BROUILLON. FCFA amounts are computed from total_ht
    # at render time, never stored (so editing total_ht later can't leave
    # stale amounts behind).
    payment_terms = models.JSONField(default=list, blank=True)
    issue_date = models.DateField(default=timezone.now)
    expiry_date = models.DateField(null=True, blank=True)
    status = models.CharField(max_length=10, choices=Status.choices, default=Status.BROUILLON)
    discount_amount = models.DecimalField(max_digits=12, decimal_places=2, default=Decimal('0'))
    total_ht = models.DecimalField(max_digits=12, decimal_places=2, default=Decimal('0'), editable=False)
    # CSS figée à la création du devis (taux des paramètres) : un devis
    # envoyé garde le montant annoncé au client. TTC = HT + TPS + CSS.
    vat_rate = models.DecimalField(max_digits=4, decimal_places=3, default=DEFAULT_VAT_RATE)
    css_rate = models.DecimalField(max_digits=4, decimal_places=3, default=DEFAULT_CSS_RATE)
    # Autres taxes de la liste des paramètres (hors TPS et CSS), figées à la
    # création comme les taux : [{name, percent}] — percent en %.
    extra_taxes = models.JSONField(default=list, blank=True)
    total_ttc = models.DecimalField(max_digits=12, decimal_places=2, default=Decimal('0'), editable=False)
    # TPS retenue à la source (régime en vigueur) : total_ttc = MTTC (HT +
    # CSS), la TPS est calculée sur le MTTC et déduite par le client. False :
    # ancien régime (TPS ajoutée), gardé pour les devis déjà envoyés.
    tps_retenue = models.BooleanField(default=True)
    # Client soumis à la retenue de TPS (repris de la fiche client quand il y
    # en a une, modifiable sur le devis).
    tps_subject = models.BooleanField(default=True)
    # Crypto-random, not a sequential/guessable ID — this token IS the
    # public tracking link's authentication (docs/backend-specifications.md
    # §7.2 `/api/v1/public/quotes/track/{tracking_token}/`).
    tracking_token = models.UUIDField(default=uuid.uuid4, unique=True, editable=False)
    # Set when the `send` action fires (ENVOYE) — the reference point for
    # "en attente depuis N jours" reminders (see core's send_quote_and_
    # invoice_reminders command). Quote has no generic updated_at to
    # reuse for this.
    sent_at = models.DateTimeField(null=True, blank=True)
    opened_at = models.DateTimeField(null=True, blank=True)
    # Cahier des charges §4.7 "Validation Client — portail de validation
    # client avec signature électronique". e-signature: a hand-drawn
    # signature (canvas, mouse/touch/pen) captured on the public
    # acceptance page, uploaded as an image, plus timestamp + IP recorded
    # as acceptance proof (see PublicQuoteAcceptView) — not a
    # third-party e-signature provider (Yousign/DocuSign), nothing in
    # this project currently justifies that cost/integration.
    signed_at = models.DateTimeField(null=True, blank=True)
    accepted_ip = models.GenericIPAddressField(null=True, blank=True)
    signature_url = models.URLField(max_length=500, blank=True)
    # Versioning for the /clone/ endpoint — a sent quote is read-only, a
    # new edit becomes a new Quote row (parent_quote -> original, version
    # incremented), never an in-place edit of something already sent.
    parent_quote = models.ForeignKey('self', on_delete=models.SET_NULL, null=True, blank=True, related_name='versions')
    version = models.PositiveSmallIntegerField(default=1)
    updated_at = models.DateTimeField(auto_now=True)
    # Accent color for the printable/preview document — picked from a
    # fixed palette in the frontend (see COLOR_SWATCHES), stored as the
    # hex value so quote-print-view.tsx doesn't need to know the palette.
    document_color = models.CharField(max_length=7, default='#123f91')

    # Décision du 13/09/2026 : un devis accepté crée automatiquement le
    # projet correspondant dans le gestionnaire de l'équipe technique (voir
    # marketing.views.PublicQuoteAcceptView) — string ref vers `projects.Project`
    # (pas `technique.Project`, l'autre modèle du même nom : c'est celui-là
    # que lit l'écran "Projets" de Technique, projects.Project a un
    # lead_project_manager nullable qui permet de créer le projet avant
    # qu'un chef de projet lui soit assigné). SET_NULL plutôt que CASCADE :
    # supprimer le devis a posteriori ne doit pas emporter le projet déjà en
    # cours de réalisation.
    project = models.ForeignKey(
        'projects.Project', on_delete=models.SET_NULL, null=True, blank=True, related_name='quotes',
    )

    class Meta(LoggedModel.Meta):
        ordering = ['-created_at']
        indexes = LoggedModel.Meta.indexes + [
            models.Index(fields=['status']),
            models.Index(fields=['created_by']),
        ]

    def __str__(self):
        return self.quote_number

    @property
    def is_locked(self):
        return self.status != self.Status.BROUILLON

    def recalculate_totals(self):
        subtotal = sum((line.total_line for line in self.lines.all()), Decimal('0'))
        self.total_ht = subtotal - self.discount_amount
        self.total_ttc = (self.total_ht * (1 + self.total_tax_rate())).quantize(Decimal('0.01'))
        self.save(update_fields=['total_ht', 'total_ttc'])

    def total_tax_rate(self) -> Decimal:
        """Taxes ajoutées au HT, en fraction (0.01 = 1 %) : CSS + autres
        taxes ; plus la TPS dans l'ancien régime (TPS ajoutée)."""
        extra = sum((Decimal(str(t.get('percent') or 0)) for t in (self.extra_taxes or [])), Decimal('0')) / 100
        added_tps = Decimal('0') if self.tps_retenue else Decimal(self.vat_rate or 0)
        return added_tps + Decimal(self.css_rate or 0) + extra

    @property
    def withheld_tps_rate(self) -> Decimal:
        """Taux de TPS retenue par le client (0 s'il n'y est pas soumis)."""
        if not self.tps_retenue or not self.tps_subject:
            return Decimal('0')
        return Decimal(self.vat_rate or 0)

    def tps_breakdown(self, base: Decimal) -> dict:
        """MTTC, TPS retenue et net à payer pour une base HT."""
        cents = Decimal('0.01')
        mttc = (base * (1 + self.total_tax_rate())).quantize(cents)
        tps = (mttc * self.withheld_tps_rate).quantize(cents)
        return {'mttc': mttc, 'tps': tps, 'net': mttc - tps}

    def tax_lines(self, base: Decimal) -> list[dict]:
        """[{name, percent, amount}] des taxes ajoutées au HT : CSS, autres
        (et TPS dans l'ancien régime). La TPS retenue est à part (tps_breakdown)."""
        lines = []
        for name, rate in (('TPS', 0 if self.tps_retenue else self.vat_rate), ('CSS', self.css_rate)):
            if rate:
                lines.append({'name': name, 'percent': Decimal(rate) * 100, 'amount': base * Decimal(rate)})
        for tax in self.extra_taxes or []:
            percent = Decimal(str(tax.get('percent') or 0))
            lines.append({'name': tax.get('name', ''), 'percent': percent, 'amount': base * percent / 100})
        return lines

    def save(self, *args, **kwargs):
        if not self.quote_number:
            year = timezone.now().year
            last = Quote.objects.filter(quote_number__startswith=f'DEV-{year}-').order_by('-quote_number').first()
            seq = int(last.quote_number.split('-')[2]) + 1 if last else 1
            self.quote_number = f'DEV-{year}-{seq:05d}'
        super().save(*args, **kwargs)


class QuoteLine(LoggedModel):
    quote = models.ForeignKey(Quote, on_delete=models.CASCADE, related_name='lines')
    service_title = models.CharField(max_length=255)
    # The devis template's middle "Description" column — a short paragraph
    # explaining the prestation, distinct from the title.
    description = models.TextField(blank=True)
    quantity = models.DecimalField(max_digits=10, decimal_places=2, default=Decimal('1'))
    unit_price = models.DecimalField(max_digits=12, decimal_places=2)
    # Recalculated server-side on every save — never trust a client-supplied
    # total_line (docs/backend-specifications.md §7.2).
    total_line = models.DecimalField(max_digits=12, decimal_places=2, editable=False)
    # Some lines in the reference template show text instead of a clean
    # number in the "Montant" column ("Offert", "10 000 FCFA (...), version
    # Free pour l'hébergement"). When set, this is what the PDF/print page
    # displays for the line instead of the computed total_line — total_line
    # still participates in the quote's totals normally.
    amount_label = models.CharField(max_length=255, blank=True)

    class Meta(LoggedModel.Meta):
        indexes = LoggedModel.Meta.indexes

    def __str__(self):
        return f'{self.service_title} x{self.quantity}'

    def save(self, *args, **kwargs):
        self.total_line = (self.quantity * self.unit_price).quantize(Decimal('0.01'))
        super().save(*args, **kwargs)
        self.quote.recalculate_totals()


class Specification(LoggedModel):
    """Cahier des charges — fonctionnel ou technique. Deliberately simple
    compared to Quote: an internal working document (Technique &
    Marketing departments, collaborative — no single owner), not a
    client-facing commercial document, so no send/accept workflow, no
    public tracking link, no signature. Same printable document shell as
    Quote (see frontend/components/admin/marketing/document-print-
    primitives.tsx) but each line is an interface + its objective instead
    of a priced prestation."""

    class SpecType(models.TextChoices):
        FONCTIONNEL = 'FONCTIONNEL', 'Fonctionnel'
        TECHNIQUE = 'TECHNIQUE', 'Technique'

    class Status(models.TextChoices):
        BROUILLON = 'BROUILLON', 'Brouillon'
        FINALISE = 'FINALISE', 'Finalisé'

    spec_number = models.CharField(max_length=20, unique=True, editable=False)
    spec_type = models.CharField(max_length=15, choices=SpecType.choices)
    title = models.CharField(max_length=255)
    # Projet/client concerné — texte libre, pas de FK (document interne,
    # pas nécessairement rattaché à un Lead/Client commercial existant).
    client_name = models.CharField(max_length=255, blank=True)
    intro_message = models.TextField(blank=True)
    description = models.TextField(blank=True)
    document_color = models.CharField(max_length=7, default='#123f91')
    status = models.CharField(max_length=10, choices=Status.choices, default=Status.BROUILLON)
    created_by = models.ForeignKey(User, on_delete=models.SET_NULL, null=True, blank=True, related_name='specifications')
    updated_at = models.DateTimeField(auto_now=True)

    class Meta(LoggedModel.Meta):
        ordering = ['-created_at']
        indexes = LoggedModel.Meta.indexes + [
            models.Index(fields=['spec_type']),
            models.Index(fields=['created_by']),
        ]

    def __str__(self):
        return f'{self.spec_number} — {self.title}'

    def save(self, *args, **kwargs):
        if not self.spec_number:
            prefix = 'CDF' if self.spec_type == self.SpecType.FONCTIONNEL else 'CDT'
            year = timezone.now().year
            last = Specification.objects.filter(spec_number__startswith=f'{prefix}-{year}-').order_by('-spec_number').first()
            seq = int(last.spec_number.split('-')[2]) + 1 if last else 1
            self.spec_number = f'{prefix}-{year}-{seq:05d}'
        super().save(*args, **kwargs)


class SpecificationLine(LoggedModel):
    specification = models.ForeignKey(Specification, on_delete=models.CASCADE, related_name='lines')
    interface_name = models.CharField(max_length=255)  # colonne "Interface"
    objective = models.TextField()  # colonne "Objectifs"

    class Meta(LoggedModel.Meta):
        indexes = LoggedModel.Meta.indexes

    def __str__(self):
        return self.interface_name


class PageSection(LoggedModel):
    """A single editable "slot" of the public marketing site — one row per
    section of one public page (docs/backend-specifications.md §7.3). The
    set of sections per page is fixed (mirrors the real page template, e.g.
    `app/page.tsx`'s hero/services/testimonials/... order) — this model
    lets Marketing edit the copy of each slot, not add/remove slots, so
    there's no create/destroy endpoint, only list + partial_update.

    `items` is a flexible JSON list whose shape depends on `section_key`
    (documented per-key in SectionKey below) — same "structured blocks, not
    freeform HTML" reasoning as BlogPost.content. `extra` holds the few
    single values a section needs beyond the common fields (documented per
    key too).

    Titles: the part written between *asterisks* is shown in the animated
    gradient on the public site (e.g. "Un projet en tête ? *Parlons-en.*")."""

    class Page(models.TextChoices):
        ACCUEIL = 'ACCUEIL', 'Accueil'
        EXPERTISE = 'EXPERTISE', 'Expertise'
        PROJETS = 'PROJETS', 'Projets'
        BLOG = 'BLOG', 'Blog'
        CONTACT = 'CONTACT', 'Contact'
        SUIVI_PROJET = 'SUIVI_PROJET', 'Suivi de projet'
        DEMARRER_PROJET = 'DEMARRER_PROJET', 'Démarrer un projet'

    class SectionKey(models.TextChoices):
        # --- Accueil ---
        # kicker: badge above the title. items: [{value, label}] — stats under
        # the hero, value like "10+" or "2 ans" (the number counts up).
        # extra: {rotating_prefix, rotating_words: [str]} — "Nous créons votre
        # site web / application mobile / …" line.
        HERO = 'hero', 'Hero'
        # items: [{title, description, points: [str], visual}] — visual picks
        # the animated illustration: "web" | "mobile" | "logiciel" | "audit".
        SERVICES = 'services', 'Services'
        # items unused — the projects shown are the ShowcaseProject rows with
        # show_on_homepage=True; kicker/title/cta only.
        RECENT_PROJECTS = 'recent_projects', 'Projets récents'
        # items: [{quote, name, role}] — not shown by the current design.
        TESTIMONIALS = 'testimonials', 'Témoignages'
        # items: [{name, role, bio, photo_url}]
        TEAM = 'team', 'Équipe'
        # title: "Ils nous font confiance" strip. items: [{name, logo_url}]
        PARTNER_LOGOS = 'partner_logos', 'Logos partenaires'
        # items unused — the post shown is the latest published BlogPost.
        BLOG_INSIGHTS = 'blog_insights', 'Aperçu blog'
        # items unused — title/subtitle/cta only (the second button is the
        # phone number from SiteSettings).
        CTA = 'cta', 'CTA final'
        # --- Expertise ---
        # title/subtitle/cta/cta_secondary. items: legacy visual panel, unused.
        EXPERTISE_HERO = 'expertise_hero', 'Hero (Expertise)'
        # items: [{icon, short, title, description}] — "Nos engagements"; the
        # first 3 are drawn on the animated diagram, `short` is their caption.
        STRATEGIC_ADVANTAGES = 'strategic_advantages', 'Avantages stratégiques'
        # items: [{phase, title, description}] — "Notre méthode".
        PROCESS_TIMELINE = 'process_timeline', 'Processus'
        # items: [{name, label}] — label is the category ("Serveur"); names
        # like "Python · Django" are split into separate orbit badges.
        TECH_STACK = 'tech_stack', 'Stack technique'
        # Not shown by the current design.
        FEATURED_CASE_STUDY = 'featured_case_study', 'Étude de cas vedette'
        # items unused — title/subtitle/cta only.
        EXPERTISE_CTA = 'expertise_cta', 'CTA (Expertise)'
        # --- Projets --- (the case studies themselves are ShowcaseProject rows)
        # items unused — title/subtitle only.
        PROJECTS_HERO = 'projects_hero', 'Hero (Projets)'
        # items unused — "Votre projet sera le prochain" card: title/subtitle/cta.
        PROJECTS_CTA = 'projects_cta', 'CTA (Projets)'
        # --- Blog --- (articles are BlogPost rows)
        # items unused — title/subtitle only.
        BLOG_HERO = 'blog_hero', 'Hero (Blog)'
        # items unused — title/subtitle/cta only.
        BLOG_CTA = 'blog_cta', 'CTA (Blog)'
        # --- Contact --- (email/phone come from SiteSettings)
        # title/subtitle. extra: {team_title, team_subtitle} — the line next to
        # the team avatars.
        CONTACT_HERO = 'contact_hero', 'Hero (Contact)'
        # title/subtitle/cta_label (submit button). items: [{label}] — the
        # "Votre besoin" choices.
        CONTACT_FORM = 'contact_form', 'Formulaire (Contact)'
        # --- Suivi de projet ---
        # items unused — title/subtitle only (the search form itself isn't editable content).
        TRACKING_HERO = 'tracking_hero', 'Hero (Suivi de projet)'
        # items: [{icon, title, description}]
        TRACKING_FEATURES = 'tracking_features', 'Fonctionnalités mises en avant'
        # --- Démarrer un projet --- the wizard's fixed fields (name, email,
        # budget, description...) aren't editorial content, but its
        # multiple-choice "questions" are — each of these 4 keys is one
        # question's answer list, kept/added/removed/reordered freely.
        # items: [{icon, title, description}] — "Objectif du projet" (step 1)
        START_PROJECT_OBJECTIFS = 'start_project_objectifs', 'Démarrer — Objectifs du projet'
        # items: [{label}] — "Type de Solution" dropdown (step 2)
        START_PROJECT_SOLUTIONS = 'start_project_solutions', 'Démarrer — Types de solution'
        # items: [{title, subtitle}] — "Délai souhaité" (step 3)
        START_PROJECT_DELAIS = 'start_project_delais', 'Démarrer — Délais'
        # items: [{icon, label}] — "Canal de communication" (step 3)
        START_PROJECT_CANAUX = 'start_project_canaux', 'Démarrer — Canaux de communication'

    page = models.CharField(max_length=20, choices=Page.choices)
    section_key = models.CharField(max_length=30, choices=SectionKey.choices)
    order = models.PositiveSmallIntegerField(default=0)
    is_active = models.BooleanField(default=True)
    kicker = models.CharField(max_length=255, blank=True)
    title = models.CharField(max_length=255, blank=True)
    subtitle = models.TextField(blank=True)
    cta_label = models.CharField(max_length=100, blank=True)
    cta_link = models.CharField(max_length=255, blank=True)
    cta_secondary_label = models.CharField(max_length=100, blank=True)
    cta_secondary_link = models.CharField(max_length=255, blank=True)
    items = models.JSONField(default=list, blank=True)
    extra = models.JSONField(default=dict, blank=True)

    class Meta(LoggedModel.Meta):
        ordering = ['page', 'order']
        constraints = [
            models.UniqueConstraint(fields=['page', 'section_key'], name='unique_page_section'),
        ]
        indexes = LoggedModel.Meta.indexes + [models.Index(fields=['page'])]

    def __str__(self):
        return f'{self.get_page_display()} — {self.get_section_key_display()}'


class ShowcaseProject(LoggedModel):
    """A public "Projets vitrine" case study — the /projects grid and
    /projects/<slug> detail page. Replaces the array that used to live in
    the frontend's lib/projects/projects.ts. `visual_icon` stores an icon
    *name* (e.g. "shield-check"), not a component — same convention as
    BlogPost.visual_icon, resolved client-side via components/dynamic-icon.

    `featured` drives the "Featured" ribbon on the /projects grid card.
    `show_on_homepage` + `order` independently control the separate
    Accueil "Projets récents" carousel — a project can be featured without
    being on the homepage, and vice versa."""

    slug = models.SlugField(max_length=255, unique=True, blank=True)
    category = models.CharField(max_length=100)
    sector = models.CharField(max_length=100)
    type = models.CharField(max_length=100)
    featured = models.BooleanField(default=False)
    show_on_homepage = models.BooleanField(default=False)
    order = models.PositiveSmallIntegerField(default=0)
    is_active = models.BooleanField(default=True)
    status_tag = models.CharField(max_length=100, blank=True)
    tag = models.CharField(max_length=100, blank=True)
    title = models.CharField(max_length=255)
    description = models.TextField(blank=True)
    visual_icon = models.CharField(max_length=100, blank=True)
    # The live/deployed product itself — distinct from this site's own
    # /projects/<slug> case-study page, which is what visitors are already
    # on when they see the "Visiter le projet" button that uses this.
    project_url = models.URLField(blank=True)
    video_src = models.URLField(max_length=1000, blank=True)
    images = models.JSONField(default=list, blank=True)
    scene_variants = models.JSONField(default=list, blank=True)
    client = models.CharField(max_length=255, blank=True)
    technologies = models.JSONField(default=list, blank=True)
    timeline = models.CharField(max_length=255, blank=True)
    lead_name = models.CharField(max_length=255, blank=True)
    lead_role = models.CharField(max_length=255, blank=True)
    challenge = models.TextField(blank=True)
    stats = models.JSONField(default=list, blank=True)
    solution = models.TextField(blank=True)
    solution_points = models.JSONField(default=list, blank=True)
    # Versions courtes pour les cartes du site vitrine (accueil, page
    # Projets) — les textes complets ci-dessus restent ceux de la fiche
    # détaillée /projects/<slug>. Vides : la carte reprend le début du texte
    # complet correspondant.
    summary = models.TextField(blank=True)
    challenge_summary = models.TextField(blank=True)
    solution_summary = models.TextField(blank=True)
    # Type de projet : réalisation web / logicielle (par défaut) ou mission de
    # communication digitale, dont la fiche publique a ses propres rubriques.
    KIND_WEB = 'WEB'
    KIND_COMMUNICATION = 'COMMUNICATION'
    KIND_CHOICES = [(KIND_WEB, 'Web et logiciel'), (KIND_COMMUNICATION, 'Communication digitale')]
    project_kind = models.CharField(max_length=20, choices=KIND_CHOICES, default=KIND_WEB)
    # Détails propres à la communication digitale (voir COMMUNICATION_KEYS) :
    # réseaux gérés, formule, objectifs, cible, ligne éditoriale, livrables
    # (« valeur | libellé »), publications phares (« réseau | lien | légende »).
    communication = models.JSONField(default=dict, blank=True)

    class Meta(LoggedModel.Meta):
        ordering = ['order', '-created_at']
        indexes = LoggedModel.Meta.indexes + [
            models.Index(fields=['slug']),
            models.Index(fields=['show_on_homepage']),
        ]

    def __str__(self):
        return self.title

    def save(self, *args, **kwargs):
        if not self.slug:
            self.slug = slugify(self.title)
        super().save(*args, **kwargs)


class SiteSettings(LoggedModel):
    """Site-wide chrome (header + footer) — a singleton (id is a UUID like
    every LoggedModel, so it's "the only row" by convention, not by a
    fixed pk). Not a page's content, so it doesn't fit PageSection's
    per-page-per-section model; there's exactly one of these, editable,
    never listed/created/destroyed via the API. Navigation links are
    deliberately NOT here — they're fixed site structure, not editorial
    content, and stay hardcoded in the frontend. `logo_url` overrides the
    static logo asset in frontend/public only when set — leave blank to
    keep it.

    items shapes:
      legal_links: [{label, href}]
      services_links: [{label}] — footer's "Services" column
      social_links: [{icon, url}] — icon is a lucide name, e.g. "globe" """

    logo_url = models.URLField(max_length=1000, blank=True)
    tagline = models.TextField(blank=True)
    # Coordonnées affichées sur le site (pied de page, page Contact, bouton
    # téléphone de l'en-tête et des appels à l'action).
    contact_email = models.EmailField(blank=True)
    contact_phone = models.CharField(max_length=50, blank=True)
    services_links = models.JSONField(default=list, blank=True)
    legal_links = models.JSONField(default=list, blank=True)
    social_links = models.JSONField(default=list, blank=True)
    copyright_text = models.CharField(max_length=255, blank=True)

    # Textes légaux — décision du 13/09/2026 : édités ici plutôt que dans un
    # PageSection, pour la même raison que le reste de ce modèle (un seul
    # exemplaire, pas un contenu par page) et pour rester au même endroit
    # que legal_links, qui pointe déjà vers ces pages publiques. Texte brut
    # (pas de rich text) : rendu tel quel côté public avec un simple
    # `whitespace-pre-wrap`, cohérent avec le reste du CMS (Quote.description
    # notamment) qui ne fait pas non plus de HTML éditable.
    cgu_text = models.TextField(blank=True, verbose_name="Conditions Générales d'Utilisation")
    cgv_text = models.TextField(blank=True, verbose_name='Conditions Générales de Vente')
    mentions_legales_text = models.TextField(blank=True, verbose_name='Mentions légales')
    politique_confidentialite_text = models.TextField(blank=True, verbose_name='Politique de confidentialité')

    def __str__(self):
        return 'Paramètres du site'

    @classmethod
    def load(cls) -> 'SiteSettings':
        obj = cls.objects.first()
        return obj if obj is not None else cls.objects.create()


class QuoteSettings(LoggedModel):
    """Singleton (same convention as SiteSettings) holding the parts of the
    devis PDF/print document that are the same across every quote: company
    contact block, accepted payment methods, the default payment-schedule
    breakdown copied onto new quotes, and the small-print footer note.
    Structural layout (which sections exist, their order) mirrors the
    reference template exactly and is NOT here — only text content is.

    items shapes:
      payment_methods: [{label}]
      default_payment_terms: [{label, percentage}] — percentage is 0-100,
        applied to a quote's total_ht at render time to get the FCFA amount"""

    company_address = models.TextField(blank=True)
    company_phone = models.CharField(max_length=100, blank=True)
    company_email = models.CharField(max_length=255, blank=True)
    # Mentions obligatoires sur les factures (le contrat de prestation, art.
    # 7.3 : « une facture mentionnant son identité, son NIF et son numéro
    # RCCM »). Valeurs de la société par défaut.
    company_rccm = models.CharField(max_length=100, blank=True, default='GA-LBV-01-2026-B12-00774')
    company_nif = models.CharField(max_length=100, blank=True, default='2026 0105 7321D')
    payment_methods = models.JSONField(default=list, blank=True)
    default_payment_terms = models.JSONField(default=list, blank=True)
    footer_note = models.TextField(blank=True)
    # Note de bas de page propre aux factures (footer_note parle du devis).
    invoice_footer_note = models.TextField(
        blank=True,
        default="Merci pour votre confiance. Merci d'indiquer le numéro de la facture lors de tout règlement.",
    )
    # Cahier des charges §4.7 "signature électronique" — the company's
    # digital stamp/seal image, uploaded once here and stamped onto every
    # devis PDF/print view and the public acceptance page once signed.
    company_stamp_url = models.URLField(max_length=1000, blank=True)

    class AmountBasis(models.TextChoices):
        HT = 'HT', 'Hors taxes'
        TTC = 'TTC', 'Toutes taxes comprises'

    # Montant mis en avant sur le devis (formulaire, aperçu, PDF, mail) :
    # TTC (TPS comprise) ou HT (sans TPS).
    amount_basis = models.CharField(max_length=3, choices=AmountBasis.choices, default=AmountBasis.TTC)

    def __str__(self):
        return 'Paramètres des devis'

    @classmethod
    def load(cls) -> 'QuoteSettings':
        obj = cls.objects.first()
        return obj if obj is not None else cls.objects.create()


class TestimonialSubmission(models.Model):
    """Témoignage envoyé depuis le formulaire public de l'accueil (bouton
    « Laisser un témoignage »). Reste en EN_ATTENTE jusqu'à revue manuelle
    par le marketing (notifié à la création, cf. views.PublicTestimonialSubmitView)
    — rien ne s'affiche seul sur le site : un admin qui approuve recopie la
    citation à la main dans PageSection(section_key=TESTIMONIALS).items via
    l'éditeur de section existant. Pas de FK vers PageSection : ce n'est pas
    du contenu structuré du site, mais une boîte de réception à trier, comme
    Lead pour les demandes de devis."""

    class Status(models.TextChoices):
        EN_ATTENTE = 'EN_ATTENTE', 'En attente'
        APPROUVE = 'APPROUVE', 'Approuvé'
        REJETE = 'REJETE', 'Rejeté'

    id = models.UUIDField(primary_key=True, default=uuid.uuid4, editable=False)
    created_at = models.DateTimeField(auto_now_add=True)
    name = models.CharField(max_length=255)
    role = models.CharField(max_length=255, blank=True)
    company_name = models.CharField(max_length=255, blank=True)
    email = models.EmailField(blank=True)
    quote = models.TextField()
    status = models.CharField(max_length=15, choices=Status.choices, default=Status.EN_ATTENTE)

    class Meta:
        ordering = ['-created_at']
        indexes = [
            models.Index(fields=['created_at']),
            models.Index(fields=['status']),
        ]

    def __str__(self):
        return f'{self.name} — {self.get_status_display()}'


DEFAULT_CONTRACT_PROVIDER_IDENTITY = (
    "SOKEN’S DIGITAL, Société à Responsabilité Limitée, dont le domicile est situé à l’entrée "
    "en face de la station de Louis, immatriculée au RCCM sous le n° GA-LBV-01-2026-B12-00774, "
    "NIF n° 2026 0105 7321D, représentée par Jackie Thierry Enock MOUBEYI en qualité de Gérant."
)
DEFAULT_CONTRACT_PREAMBLE = (
    "Le Client souhaite confier au Prestataire la réalisation de prestations de conception de "
    "solutions digitales pour accélérer sa transformation numérique. Le Prestataire déclare "
    "disposer des compétences, des moyens et des autorisations nécessaires pour les exécuter."
)


def default_contract_schedule():
    """Échéancier du modèle de contrat (article 7.3)."""
    return [
        {'label': 'À la signature du contrat et réception de la facture', 'percentage': 20},
        {'label': 'Au lancement des travaux', 'percentage': 30},
        {'label': 'À la livraison des livrables', 'percentage': 50},
    ]


class ContractSettings(LoggedModel):
    """Singleton (même convention que QuoteSettings) : ce qui est commun à
    tous les contrats de prestation — identité du Prestataire, signataire,
    ville, filigrane de fond de page."""

    class Watermark(models.TextChoices):
        BALANCE = 'BALANCE', 'Balance (par défaut)'
        IMAGE = 'IMAGE', 'Image personnalisée'
        AUCUN = 'AUCUN', 'Aucun filigrane'

    provider_identity = models.TextField(default=DEFAULT_CONTRACT_PROVIDER_IDENTITY)
    provider_signatory = models.CharField(
        max_length=255, default='Jackie Thierry Enock MOUBEYI, Gérant',
    )
    # Ville de signature et des juridictions compétentes (articles 16 et 17).
    city = models.CharField(max_length=100, default='Libreville')
    watermark = models.CharField(max_length=10, choices=Watermark.choices, default=Watermark.BALANCE)
    watermark_url = models.URLField(max_length=1000, blank=True)
    # Opacité de l'image personnalisée (la balance est déjà grise claire).
    watermark_opacity = models.PositiveSmallIntegerField(default=15)
    # Cachet / signature des paramètres des documents, dans le cadre du
    # Prestataire.
    apply_stamp = models.BooleanField(default=True)

    def __str__(self):
        return 'Paramètres des contrats'

    @classmethod
    def load(cls) -> 'ContractSettings':
        obj = cls.objects.first()
        return obj if obj is not None else cls.objects.create()


class ServiceContract(LoggedModel):
    """Contrat de prestation de services avec un client, d'après le modèle
    de Soken's Digital (droit gabonais). Le texte des articles est fixe
    (marketing.contract_document) ; seules les variables sont ici. Les
    coordonnées du client sont copiées, pour que le contrat ne change pas
    si la fiche client est modifiée ensuite."""

    class Status(models.TextChoices):
        BROUILLON = 'BROUILLON', 'Brouillon'
        ENVOYE = 'ENVOYE', 'Envoyé'
        SIGNE = 'SIGNE', 'Signé'

    class Renewal(models.TextChoices):
        TERME = 'TERME', 'Prend fin à son terme'
        RENOUVELABLE = 'RENOUVELABLE', 'Renouvelable par accord écrit'

    class AmountBasis(models.TextChoices):
        HT = 'HT', 'Hors taxes'
        TTC = 'TTC', 'Toutes taxes comprises'

    class ContractType(models.TextChoices):
        PRESTATION = 'PRESTATION', 'Prestation de services'
        PARTENARIAT = 'PARTENARIAT', 'Partenariat'

    contract_number = models.CharField(max_length=20, unique=True, editable=False)
    # Prestation (modèle de prestation de services) ou partenariat (modèle
    # et clauses à part, voir contract_document.partnership_blocks).
    contract_type = models.CharField(max_length=12, choices=ContractType.choices, default=ContractType.PRESTATION)
    status = models.CharField(max_length=10, choices=Status.choices, default=Status.BROUILLON)
    created_by = models.ForeignKey(
        User, on_delete=models.SET_NULL, null=True, blank=True, related_name='service_contracts',
    )
    client = models.ForeignKey(
        'administration.Client', on_delete=models.SET_NULL, null=True, blank=True,
        related_name='service_contracts',
    )
    quote = models.ForeignKey(
        Quote, on_delete=models.SET_NULL, null=True, blank=True, related_name='contracts',
    )
    # Client soumis à la retenue de TPS : l'article 7 présente le net à payer
    # (MTTC − TPS) et l'obligation de déclarer et reverser la TPS.
    tps_subject = models.BooleanField(default=True)

    # Le Client
    client_name = models.CharField(max_length=255, blank=True)
    client_legal_form = models.CharField(max_length=255, blank=True)
    client_address = models.CharField(max_length=500, blank=True)
    client_rccm = models.CharField(max_length=100, blank=True)
    client_nif = models.CharField(max_length=100, blank=True)
    client_representative = models.CharField(max_length=255, blank=True)
    client_email = models.CharField(max_length=255, blank=True)

    preamble = models.TextField(default=DEFAULT_CONTRACT_PREAMBLE, blank=True)
    services_description = models.TextField(blank=True)

    # Article 4 — Durée
    start_date = models.DateField(null=True, blank=True)
    duration = models.CharField(max_length=100, blank=True)
    renewal = models.CharField(max_length=15, choices=Renewal.choices, default=Renewal.TERME)
    renewal_notice_days = models.PositiveSmallIntegerField(default=30)

    # Article 7 — Prix et paiement
    amount = models.DecimalField(max_digits=14, decimal_places=0, default=Decimal('0'))
    amount_basis = models.CharField(max_length=3, choices=AmountBasis.choices, default=AmountBasis.HT)
    payment_schedule = models.JSONField(default=default_contract_schedule, blank=True)
    first_payment_days = models.PositiveSmallIntegerField(default=30)
    payment_methods = models.CharField(max_length=255, default='par chèque, par mobile money ou en espèces', blank=True)
    late_penalty_rate = models.DecimalField(max_digits=4, decimal_places=1, default=Decimal('2'))

    # Article 8 — Frais et débours
    expenses_covered = models.BooleanField(default=False)
    expenses_threshold = models.DecimalField(max_digits=14, decimal_places=0, null=True, blank=True)

    # Articles 9 et 10
    confidentiality_years = models.PositiveSmallIntegerField(default=5)
    liability_cap = models.CharField(max_length=255, default='au montant total du prix du contrat', blank=True)
    insurance = models.CharField(max_length=500, blank=True)

    # Partenariat : objet, engagements réciproques (lignes « - »),
    # dispositions financières, exclusivité.
    partnership_purpose = models.TextField(blank=True)
    provider_commitments = models.TextField(blank=True, default=contract_defaults.DEFAULT_PROVIDER_COMMITMENTS)
    partner_commitments = models.TextField(blank=True, default=contract_defaults.DEFAULT_PARTNER_COMMITMENTS)
    financial_terms = models.TextField(blank=True, default=contract_defaults.DEFAULT_FINANCIAL_TERMS)
    exclusivity = models.BooleanField(default=False)

    # Annexes
    annex_specifications = models.TextField(blank=True)
    annex_pricing = models.TextField(blank=True)

    # Signatures
    signing_date = models.DateField(null=True, blank=True)
    client_signatory = models.CharField(max_length=255, blank=True)
    provider_signatory = models.CharField(max_length=255, blank=True)

    document_color = models.CharField(max_length=7, default='#1f3864')
    show_header = models.BooleanField(default=True)
    sent_at = models.DateTimeField(null=True, blank=True)
    updated_at = models.DateTimeField(auto_now=True)

    class Meta(LoggedModel.Meta):
        ordering = ['-created_at']

    def __str__(self):
        return self.contract_number

    def save(self, *args, **kwargs):
        if not self.contract_number:
            year = timezone.now().year
            last = (
                ServiceContract.objects.filter(contract_number__startswith=f'CTR-{year}-')
                .order_by('-contract_number').first()
            )
            seq = int(last.contract_number.split('-')[2]) + 1 if last else 1
            self.contract_number = f'CTR-{year}-{seq:04d}'
        super().save(*args, **kwargs)
