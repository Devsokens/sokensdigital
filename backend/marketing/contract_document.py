"""Texte du contrat de prestation de services, d'après le modèle de Soken's
Digital, découpé en blocs (titres, paragraphes, puces, signatures…).

Le PDF (marketing/contract_pdf.html) et l'aperçu de l'admin
(frontend/components/admin/contracts/contract-blocks.ts) construisent les
mêmes blocs à partir des mêmes données : modifier les deux ensemble.

Dans le texte, **gras** marque les passages en gras. Une donnée manquante
s'affiche entre crochets, comme dans le modèle (« [adresse] »)."""
from datetime import date
from decimal import Decimal, ROUND_HALF_UP

MONTHS = [
    'janvier', 'février', 'mars', 'avril', 'mai', 'juin', 'juillet', 'août',
    'septembre', 'octobre', 'novembre', 'décembre',
]

_UNITS = [
    'zéro', 'un', 'deux', 'trois', 'quatre', 'cinq', 'six', 'sept', 'huit', 'neuf', 'dix',
    'onze', 'douze', 'treize', 'quatorze', 'quinze', 'seize',
]
_TENS = {2: 'vingt', 3: 'trente', 4: 'quarante', 5: 'cinquante', 6: 'soixante'}


def _below_100(n: int, final: bool) -> str:
    if n < 17:
        return _UNITS[n]
    if n < 20:
        return 'dix-' + _UNITS[n - 10]
    tens, unit = divmod(n, 10)
    if tens == 7:
        return 'soixante et onze' if unit == 1 else 'soixante-' + _below_100(10 + unit, final)
    if tens == 9:
        return 'quatre-vingt-' + _below_100(10 + unit, final)
    if tens == 8:
        if unit == 0:
            return 'quatre-vingts' if final else 'quatre-vingt'
        return 'quatre-vingt-' + _UNITS[unit]
    word = _TENS[tens]
    if unit == 0:
        return word
    if unit == 1:
        return word + ' et un'
    return word + '-' + _UNITS[unit]


def _below_1000(n: int, final: bool) -> str:
    hundreds, rest = divmod(n, 100)
    parts = []
    if hundreds:
        if hundreds == 1:
            parts.append('cent')
        else:
            parts.append(_UNITS[hundreds] + ' cent' + ('s' if rest == 0 and final else ''))
    if rest:
        parts.append(_below_100(rest, final))
    return ' '.join(parts)


def amount_in_words(value) -> str:
    """2 500 000 → « deux millions cinq cent mille » (orthographe
    traditionnelle : cents / quatre-vingts au pluriel en fin de nombre)."""
    n = int(Decimal(value or 0).quantize(Decimal('1'), rounding=ROUND_HALF_UP))
    if n == 0:
        return 'zéro'
    parts = []
    for size, name in ((10 ** 9, 'milliard'), (10 ** 6, 'million')):
        count, n = divmod(n, size)
        if count:
            parts.append(_below_1000(count, True) + ' ' + name + ('s' if count > 1 else ''))
    thousands, n = divmod(n, 1000)
    if thousands:
        parts.append('mille' if thousands == 1 else _below_1000(thousands, False) + ' mille')
    if n:
        parts.append(_below_1000(n, True))
    return ' '.join(parts)


def fcfa(value) -> str:
    amount = Decimal(value or 0).quantize(Decimal('1'), rounding=ROUND_HALF_UP)
    return f'{amount:,.0f}'.replace(',', ' ')


def long_date(value) -> str:
    if not value:
        return ''
    if isinstance(value, str):
        value = date.fromisoformat(value[:10])
    day = '1er' if value.day == 1 else str(value.day)
    return f'{day} {MONTHS[value.month - 1]} {value.year}'


def _number(value) -> str:
    """2 → « 2 », 2.5 → « 2,5 »."""
    d = Decimal(str(value or 0)).normalize()
    return f'{d:f}'.replace('.', ',')


def _or(value, placeholder: str) -> str:
    value = (value or '').strip() if isinstance(value, str) else value
    return value if value else f'[{placeholder}]'


def _paragraphs(text: str) -> list[str]:
    return [block.strip() for block in (text or '').split('\n\n') if block.strip()]


def _text_blocks(text: str) -> list[dict]:
    """Texte libre : un paragraphe par bloc, les lignes « - … » en puces."""
    blocks = []
    for para in _paragraphs(text):
        lines = [line.strip() for line in para.split('\n') if line.strip()]
        if lines and all(line[:2] in ('- ', '• ') for line in lines):
            blocks.extend({'t': 'li', 'text': line[2:].strip()} for line in lines)
        else:
            blocks.append({'t': 'p', 'text': '\n'.join(lines)})
    return blocks


def price_breakdown(c: dict, settings: dict) -> dict:
    """Détail du montant à payer, comme sur le devis et la facture :
    Prestation (MHT), taxes ajoutées (CSS…), MTTC, TPS retenue à la source
    par le client (calculée sur le MTTC) et net à payer. Montant saisi HT :
    c'est le MHT ; saisi TTC : c'est le MTTC."""
    amount = Decimal(str(c.get('amount') or 0))
    taxes = settings.get('taxes') or []
    added = [(t['name'], Decimal(str(t['percent']).replace(',', '.'))) for t in taxes if str(t['name']).upper() != 'TPS']
    tps_pct = next((Decimal(str(t['percent']).replace(',', '.')) for t in taxes if str(t['name']).upper() == 'TPS'), Decimal('0'))
    if c.get('tps_subject') is False:
        tps_pct = Decimal('0')
    rate = sum((pct for _, pct in added), Decimal('0')) / 100
    mht = amount if c.get('amount_basis') != 'TTC' else amount / (1 + rate)
    lines = [{'name': name, 'percent': pct, 'amount': mht * pct / 100} for name, pct in added]
    mttc = mht + sum((line['amount'] for line in lines), Decimal('0'))
    tps = mttc * tps_pct / 100
    return {'mht': mht, 'lines': lines, 'mttc': mttc, 'tps_percent': tps_pct, 'tps': tps, 'net': mttc - tps}


def contract_blocks(c: dict, settings: dict) -> list[dict]:
    """Blocs du contrat. `c` : champs du contrat (comme le sérialiseur) ;
    `settings` : identité du Prestataire, signataire, ville, adresse et
    e-mail de la société."""
    city = settings.get('city') or 'Libreville'
    ht = c.get('amount_basis') != 'TTC'
    amount = Decimal(str(c.get('amount') or 0))
    schedule = [t for t in (c.get('payment_schedule') or []) if isinstance(t, dict)]

    client_parts = [f"{_or(c.get('client_name'), 'Dénomination sociale ou nom et prénom')}"]
    client_parts.append(_or(c.get('client_legal_form'), 'forme juridique, capital social en FCFA'))
    client_text = (
        ', '.join(client_parts)
        + f", dont le siège est situé à {_or(c.get('client_address'), 'adresse complète, Gabon')}"
        + f", immatriculé(e) au RCCM sous le n° {_or(c.get('client_rccm'), 'numéro')}"
        + f", NIF n° {_or(c.get('client_nif'), 'numéro')}"
        + f", représenté(e) par {_or(c.get('client_representative'), 'nom, prénom et qualité du signataire')}"
        + ', dûment habilité(e) à cet effet.'
    )

    b: list[dict] = [
        {'t': 'title', 'text': 'CONTRAT DE PRESTATION DE SERVICES'},
        {'t': 'section', 'text': 'ENTRE LES SOUSSIGNÉS'},
        {'t': 'p', 'text': settings.get('provider_identity') or ''},
        {'t': 'p', 'text': 'Ci-après désigné « **le Prestataire** »,'},
        {'t': 'p', 'text': '**ET**'},
        {'t': 'p', 'text': client_text},
        {'t': 'p', 'text': 'Ci-après désigné « **le Client** »,'},
        {'t': 'p', 'text': 'Le Prestataire et le Client sont désignés ensemble « les Parties » et individuellement « une Partie ».'},
        {'t': 'section', 'text': 'PRÉAMBULE'},
    ]
    b += [{'t': 'p', 'text': p} for p in _paragraphs(c.get('preamble'))]
    b.append({'t': 'p', 'text': 'Les Parties se sont rapprochées et ont convenu ce qui suit.'})

    b += [
        {'t': 'article', 'text': 'Article 1 – Objet'},
        {'t': 'p', 'text': 'Le présent contrat a pour objet de définir les conditions dans lesquelles le Prestataire réalise, au profit du Client, les prestations décrites à l’article 3 et à l’Annexe 1.'},
        {'t': 'article', 'text': 'Article 2 – Nature du contrat'},
        {'t': 'p', 'text': 'Le présent contrat est un contrat de louage d’ouvrage et d’industrie (contrat d’entreprise) régi par le Code civil gabonais. Il ne constitue ni un contrat de travail, ni un mandat, ni un contrat de société.'},
        {'t': 'p', 'text': 'Le Prestataire exécute les prestations en toute indépendance, avec ses propres moyens, et organise librement son travail. Il n’existe aucun lien de subordination entre les Parties. Le Prestataire reste seul responsable de ses obligations sociales, fiscales et déclaratives, ainsi que de celles de son personnel éventuel.'},
        {'t': 'article', 'text': 'Article 3 – Description des prestations'},
    ]
    services = _text_blocks(c.get('services_description'))
    if services:
        b.append({'t': 'p', 'text': 'Le Prestataire s’engage à réaliser les prestations suivantes :'})
        b += services
        b.append({'t': 'p', 'text': 'Le détail figure en Annexe 1.'})
    else:
        b.append({'t': 'p', 'text': 'Le Prestataire s’engage à réaliser les prestations suivantes : [description précise des tâches, livrables, normes de qualité attendues et critères de réception]. Le détail figure en Annexe 1.'})
    b.append({'t': 'p', 'text': 'Tout ajout ou modification de prestations fait l’objet d’un avenant écrit signé par les deux Parties.'})

    start = _or(long_date(c.get('start_date')), 'date')
    duration = (c.get('duration') or '').strip()
    term = f'pour une durée de {duration}' if duration else 'jusqu’à la réalisation complète des prestations'
    if c.get('renewal') == 'RENOUVELABLE':
        renewal = f"Il est renouvelable par accord écrit des Parties, au plus tard {c.get('renewal_notice_days') or 30} jours avant l’échéance."
    else:
        renewal = 'Il prend fin de plein droit à son terme.'
    b += [
        {'t': 'article', 'text': 'Article 4 – Durée'},
        {'t': 'p', 'text': f'Le contrat prend effet le {start} {term}. {renewal}'},
        {'t': 'section', 'text': 'OBLIGATIONS'},
        {'t': 'article', 'text': 'Article 5 – Obligations du Prestataire'},
        {'t': 'p', 'text': 'Le Prestataire s’engage à :'},
        {'t': 'li', 'text': 'Exécuter les prestations avec diligence, professionnalisme et dans les délais convenus ;'},
        {'t': 'li', 'text': 'Informer le Client de toute difficulté pouvant affecter l’exécution du contrat ;'},
        {'t': 'li', 'text': 'Respecter la réglementation gabonaise applicable à son activité, notamment en matière fiscale, sociale et professionnelle ;'},
        {'t': 'li', 'text': 'Remettre au Client les livrables conformes au cahier des charges.'},
        {'t': 'article', 'text': 'Article 6 – Obligations du Client'},
        {'t': 'p', 'text': 'Le Client s’engage à :'},
        {'t': 'li', 'text': 'Fournir au Prestataire les informations, documents et accès nécessaires à l’exécution des prestations ;'},
        {'t': 'li', 'text': 'Collaborer de bonne foi et répondre dans un délai raisonnable aux demandes du Prestataire ;'},
        {'t': 'li', 'text': 'Procéder à la réception des livrables et payer le prix dans les conditions de l’article 7.'},
    ]

    detail = price_breakdown(c, settings)
    net = detail['net']
    if amount > 0:
        price = f'{fcfa(net)} ({amount_in_words(net)}) francs CFA (FCFA)'
    else:
        price = '[montant en chiffres et en lettres] francs CFA (FCFA)'
    if schedule:
        steps = ' ; '.join(
            f"{_number(t.get('percentage'))} % {(t.get('label') or '').strip()[:1].lower()}{(t.get('label') or '').strip()[1:]}"
            for t in schedule
        )
        first = schedule[0]
        first_pct = _number(first.get('percentage'))
        schedule_text = (
            f'Le règlement intégral du Prestataire est échelonné de la manière suivante : {steps}. '
            f"Le premier paiement, égal à {first_pct} % du montant à payer, intervient dans un délai de "
            f"{c.get('first_payment_days') or 30} jours à compter de la réception de la facture"
        )
    else:
        schedule_text = (
            'Le règlement intervient dans un délai de '
            f"{c.get('first_payment_days') or 30} jours à compter de la réception de la facture"
        )
    methods = (c.get('payment_methods') or '').strip()
    schedule_text += f', {methods}.' if methods else '.'
    # 7.3 : chaque taxe nommée avec son taux (« la TPS de 9,5 %, la CSS de 1 % »).
    tax_items = [f"la {t['name']} de {_number(t['percent'])} %" for t in (settings.get('taxes') or [])]
    invoice_taxes = ', '.join(tax_items) + ', ' if tax_items else ''
    # Taxes de la liste des paramètres des documents (TPS, CSS, autres).
    added_names = ', '.join(f"{line['name']} {_number(line['percent'])} %" for line in detail['lines'])
    if not added_names:
        taxes = 'Aucune taxe ne s’ajoute au montant hors taxes à la date du présent contrat.'
    else:
        taxes = f'Les taxes en vigueur ({added_names}, calculées sur le montant hors taxes) s’ajoutent au montant hors taxes pour former le montant toutes taxes comprises (MTTC).'
    tps_pct = _number(detail['tps_percent'])
    b += [
        {'t': 'article', 'text': 'Article 7 – Prix et modalités de paiement'},
        {'t': 'p', 'text': f'**7.1 Prix.** En contrepartie des prestations, le Client verse au Prestataire le net à payer, soit la somme de {price}, selon l’échéancier de l’article 7.3, détaillé en Annexe 2. Détail du montant à payer :'},
    ]
    if amount > 0:
        b.append({'t': 'li', 'text': f"Prestation (MHT) : {fcfa(detail['mht'])} FCFA ;"})
        b += [{'t': 'li', 'text': f"{line['name']} {_number(line['percent'])} % : {fcfa(line['amount'])} FCFA ;"} for line in detail['lines']]
        b.append({'t': 'li', 'text': f"MTTC : {fcfa(detail['mttc'])} FCFA ;"})
        if detail['tps']:
            b.append({'t': 'li', 'text': f"TPS {tps_pct} % : {fcfa(detail['tps'])} FCFA, retenue, déclarée et reversée aux impôts par le Client ;"})
        b.append({'t': 'li', 'text': f"**Net à payer : {fcfa(net)} FCFA.**"})
    tps_clause = ''
    if detail['tps_percent']:
        withheld = f"{fcfa(detail['tps'])} FCFA" if amount > 0 else '[montant]'
        tps_clause = (
            f' Dans le cas d’espèce, le Client est tenu de procéder à une retenue du montant de {withheld} correspondant à la TPS de {tps_pct} %, '
            'de la déclarer et de la reverser aux impôts. L’attestation de déclaration et de versement de la TPS est attendue par le Prestataire. '
            'À défaut, le Client s’expose à des sanctions fiscales.'
        )
    b += [
        {'t': 'p', 'text': f'**7.2 Taxes.** {taxes} Chaque Partie supporte les impôts et taxes qui lui incombent selon la législation fiscale gabonaise.{tps_clause}'},
        {'t': 'p', 'text': f'**7.3 Facturation et paiement.** Le Prestataire émet une facture mentionnant son identité, son NIF et son numéro RCCM, la désignation des prestations, le montant hors taxes, {invoice_taxes}et le montant total. {schedule_text}'},
        {'t': 'p', 'text': f"**7.4 Retard de paiement.** Tout retard de paiement entraîne de plein droit, après mise en demeure restée sans effet pendant 8 jours, des pénalités de retard au taux de {_number(c.get('late_penalty_rate') or 2)} % par mois, sans préjudice de tous autres droits du Prestataire."},
    ]

    if c.get('expenses_covered'):
        expenses = 'Les frais de déplacement, d’hébergement et autres débours engagés pour l’exécution des prestations sont pris en charge par le Client, sur présentation de justificatifs'
        threshold = c.get('expenses_threshold')
        if threshold not in (None, '') and Decimal(str(threshold)) > 0:
            expenses += f' et après accord écrit préalable pour tout montant supérieur à {fcfa(threshold)} FCFA.'
        else:
            expenses += '.'
    else:
        expenses = 'Les frais de déplacement, d’hébergement et autres débours engagés pour l’exécution des prestations ne sont pas pris en charge par le Client.'
    liability = (c.get('liability_cap') or '').strip() or 'au montant total du prix du contrat'
    insurance = (c.get('insurance') or '').strip()
    responsibility = (
        'Le Prestataire répond des dommages directs causés au Client par sa faute dans l’exécution des prestations. '
        f'Sauf faute lourde ou dolosive, sa responsabilité est limitée {liability} et ne couvre pas les dommages indirects.'
    )
    if insurance:
        responsibility += f' Le Prestataire déclare avoir souscrit {insurance} et en fournit l’attestation sur demande.'
    b += [
        {'t': 'article', 'text': 'Article 8 – Frais et débours'},
        {'t': 'p', 'text': expenses},
        {'t': 'article', 'text': 'Article 9 – Confidentialité'},
        {'t': 'p', 'text': f'Chaque Partie s’engage à garder strictement confidentielles les informations de toute nature (techniques, commerciales, financières, personnelles) dont elle a connaissance du fait du contrat, et à ne les utiliser que pour son exécution. Cette obligation s’applique pendant toute la durée du contrat et reste sous réserve de l’autorisation dudit client même après son terme. Elle ne s’applique pas aux informations tombées dans le domaine public sans faute de la Partie qui les détient, ni à celles dont la loi ou une décision de justice impose la divulgation.'},
        {'t': 'sub', 'text': 'Protection des données à caractère personnel'},
        {'t': 'p', 'text': 'Lorsque l’exécution du contrat implique le traitement de données à caractère personnel, chaque Partie s’engage à respecter la législation gabonaise en vigueur sur la protection de ces données, à ne les traiter que sur instruction documentée du Client et pour les finalités du contrat, à en assurer la sécurité et à les restituer ou les détruire à la fin du contrat.'},
        {'t': 'article', 'text': 'Article 10 – Responsabilité et assurance'},
        {'t': 'p', 'text': responsibility},
        {'t': 'article', 'text': 'Article 11 – Force majeure'},
        {'t': 'p', 'text': 'Aucune Partie n’est responsable de l’inexécution de ses obligations lorsqu’elle résulte d’un événement imprévisible, irrésistible et extérieur à sa volonté. La Partie concernée informe l’autre sans délai. Si l’événement dure plus de 30 jours, chaque Partie peut résilier le contrat par lettre recommandée, sans indemnité.'},
        {'t': 'article', 'text': 'Article 12 – Résiliation'},
        {'t': 'p', 'text': '**12.1 Pour manquement.** En cas de manquement grave d’une Partie à ses obligations, non réparé dans un délai de 15 jours après mise en demeure par lettre recommandée avec accusé de réception ou par acte extrajudiciaire, l’autre Partie peut résilier le contrat de plein droit, sans préjudice de dommages et intérêts.'},
        {'t': 'p', 'text': '**12.2 Pour convenance.** Chaque Partie peut mettre fin au contrat, sans motif, moyennant un préavis écrit de 30 jours. Les prestations déjà réalisées sont alors payées au prorata de leur avancement.'},
        {'t': 'article', 'text': 'Article 13 – Sous-traitance et cession'},
        {'t': 'p', 'text': 'Le Prestataire ne peut sous-traiter tout ou partie des prestations, ni céder le contrat, sans l’accord écrit préalable du Client. Il reste, dans tous les cas, seul responsable envers le Client.'},
        {'t': 'article', 'text': 'Article 14 – Intégralité et modification'},
        {'t': 'p', 'text': 'Le contrat et ses annexes expriment l’intégralité de l’accord des Parties et remplacent tout accord antérieur sur le même objet. Toute modification doit faire l’objet d’un avenant écrit signé des deux Parties.'},
    ]

    client_contact = ', '.join(x for x in [(c.get('client_address') or '').strip(), (c.get('client_email') or '').strip()] if x)
    company_address = ', '.join(line.strip() for line in (settings.get('company_address') or '').split('\n') if line.strip())
    provider_contact = ', '.join(x for x in [company_address, (settings.get('company_email') or '').strip()] if x)
    b += [
        {'t': 'article', 'text': 'Article 15 – Notifications'},
        {'t': 'p', 'text': f"Toute notification est faite par écrit, par lettre recommandée avec accusé de réception, par remise en main propre contre décharge ou par courriel avec accusé de réception, aux adresses suivantes : Client : {_or(client_contact, 'adresse, courriel')} ; Prestataire : {_or(provider_contact, 'adresse, courriel')}. Tout changement d’adresse est notifié à l’autre Partie."},
        {'t': 'article', 'text': 'Article 16 – Loi applicable et règlement des litiges'},
        {'t': 'p', 'text': f'Le contrat est soumis au droit gabonais. Les Parties s’efforcent de régler à l’amiable tout différend relatif à sa formation, son interprétation ou son exécution, dans un délai de 30 jours à compter de la notification du différend. À défaut, le litige est soumis aux juridictions compétentes de {city}.'},
        {'t': 'article', 'text': 'Article 17 – Élection de domicile'},
        {'t': 'p', 'text': 'Pour l’exécution du contrat, les Parties font élection de domicile en leurs sièges ou adresses respectifs indiqués en tête des présentes.'},
        {'t': 'closing', 'text': f"Fait à {city}, le {_or(long_date(c.get('signing_date')), 'date')}, en deux exemplaires originaux, un pour chaque Partie."},
        {
            't': 'signatures',
            'left_label': 'Pour le Client',
            'right_label': 'Pour le Prestataire',
            'client': (c.get('client_signatory') or '').strip(),
            'provider': (c.get('provider_signatory') or '').strip() or settings.get('provider_signatory') or '',
        },
    ]

    b.append({'t': 'annex', 'text': 'ANNEXE 1 – Cahier des charges', 'break': True})
    specs = _text_blocks(c.get('annex_specifications'))
    b += specs or [{'t': 'p', 'text': '[Description détaillée des prestations, livrables, délais, critères de réception.]'}]

    b.append({'t': 'annex', 'text': 'ANNEXE 2 – Tarifs et calendrier de paiement'})
    if schedule and amount > 0:
        rows = []
        for t in schedule:
            pct = Decimal(str(t.get('percentage') or 0))
            rows.append({
                'label': (t.get('label') or '').strip(),
                'percentage': f'{_number(pct)} %',
                'amount': f'{fcfa(net * pct / 100)} FCFA',
            })
        share = sum((Decimal(str(t.get('percentage') or 0)) for t in schedule), Decimal('0'))
        # Échéances calculées sur le net à payer (ce que le Client verse).
        b.append({
            't': 'schedule', 'rows': rows, 'total_percentage': f'{_number(share)} %',
            'total': f'{fcfa(net * share / 100)} FCFA (net à payer)',
        })
    pricing = _text_blocks(c.get('annex_pricing'))
    if pricing:
        b += pricing
    elif not (schedule and amount > 0):
        b.append({'t': 'p', 'text': '[Grille tarifaire, échéancier, jalons.]'})
    for block in b:
        if 'text' in block:
            block['text'] = typography(block['text'])
    return b


def typography(text: str) -> str:
    """Espaces insécables de la typographie française : « x », x :, x ;, 20 %."""
    for old, new in (
        ('« ', '«\u00a0'), (' »', '\u00a0»'), (' :', '\u00a0:'), (' ;', '\u00a0;'), (' %', '\u00a0%'),
    ):
        text = text.replace(old, new)
    return text


# --- Contrat de partenariat ------------------------------------------------
# Modèle à part : ni prix ni échéancier, mais des engagements réciproques,
# des dispositions financières libres et une exclusivité facultative.

DEFAULT_PARTNERSHIP_PREAMBLE = (
    'Soken’s Digital est une entreprise spécialisée dans la conception de solutions digitales. '
    'Le Partenaire souhaite s’associer à Soken’s Digital afin de mener des actions communes. '
    'Les Parties ont souhaité formaliser les conditions de leur collaboration.'
)
DEFAULT_PROVIDER_COMMITMENTS = (
    '- Mettre à disposition son expertise en conception de solutions digitales pour les actions communes ;\n'
    '- Affecter au partenariat les ressources humaines et techniques convenues entre les Parties ;\n'
    '- Informer le Partenaire de l’avancement des actions et de toute difficulté rencontrée ;\n'
    '- Mentionner le Partenaire dans ses communications relatives aux actions communes.'
)
DEFAULT_PARTNER_COMMITMENTS = (
    '- Contribuer aux actions communes selon les moyens convenus entre les Parties ;\n'
    '- Faire connaître l’offre de Soken’s Digital auprès de son réseau et de ses bénéficiaires ;\n'
    '- Fournir en temps utile les informations, contenus et accès nécessaires ;\n'
    '- Mentionner Soken’s Digital dans ses communications relatives aux actions communes.'
)
DEFAULT_FINANCIAL_TERMS = (
    'Sauf stipulation contraire, chaque Partie supporte les coûts liés à l’exécution de ses propres '
    'engagements. Toute contribution financière, toute rémunération ou tout partage de recettes lié '
    'au partenariat fait l’objet d’un accord écrit préalable des Parties, annexé au présent contrat.'
)


def _party_text(c: dict) -> str:
    return (
        f"{_or(c.get('client_name'), 'Dénomination sociale ou nom et prénom')}"
        f", {_or(c.get('client_legal_form'), 'forme juridique, capital social en FCFA')}"
        f", dont le siège est situé à {_or(c.get('client_address'), 'adresse complète, Gabon')}"
        f", immatriculé(e) au RCCM sous le n° {_or(c.get('client_rccm'), 'numéro')}"
        f", NIF n° {_or(c.get('client_nif'), 'numéro')}"
        f", représenté(e) par {_or(c.get('client_representative'), 'nom, prénom et qualité du signataire')}"
        ', dûment habilité(e) à cet effet.'
    )


def partnership_blocks(c: dict, settings: dict) -> list[dict]:
    city = settings.get('city') or 'Libreville'
    b: list[dict] = [
        {'t': 'title', 'text': 'CONTRAT DE PARTENARIAT'},
        {'t': 'section', 'text': 'ENTRE LES SOUSSIGNÉS'},
        {'t': 'p', 'text': settings.get('provider_identity') or ''},
        {'t': 'p', 'text': 'Ci-après désignée « **Soken’s Digital** »,'},
        {'t': 'p', 'text': '**ET**'},
        {'t': 'p', 'text': _party_text(c)},
        {'t': 'p', 'text': 'Ci-après désigné « **le Partenaire** »,'},
        {'t': 'p', 'text': 'Soken’s Digital et le Partenaire sont désignés ensemble « les Parties » et individuellement « une Partie ».'},
        {'t': 'section', 'text': 'PRÉAMBULE'},
    ]
    b += [{'t': 'p', 'text': p} for p in _paragraphs(c.get('preamble'))]
    b.append({'t': 'p', 'text': 'Les Parties se sont rapprochées et ont convenu ce qui suit.'})

    b.append({'t': 'article', 'text': 'Article 1 – Objet'})
    purpose = _text_blocks(c.get('partnership_purpose'))
    if purpose:
        b.append({'t': 'p', 'text': 'Le présent contrat a pour objet de définir les conditions dans lesquelles les Parties collaborent en vue de :'})
        b += purpose
    else:
        b.append({'t': 'p', 'text': 'Le présent contrat a pour objet de définir les conditions dans lesquelles les Parties collaborent en vue de : [objet précis du partenariat, actions communes, public visé].'})

    b += [
        {'t': 'article', 'text': 'Article 2 – Nature du partenariat'},
        {'t': 'p', 'text': 'Le présent contrat ne crée entre les Parties ni société, ni association, ni entreprise commune dotée de la personnalité morale, ni lien de subordination. Chaque Partie conserve son indépendance juridique, commerciale et financière, reste seule responsable de ses actes et ne peut engager l’autre Partie sans son accord écrit préalable.'},
    ]

    start = _or(long_date(c.get('start_date')), 'date')
    duration = (c.get('duration') or '').strip()
    if duration:
        if c.get('renewal') == 'RENOUVELABLE':
            end = f"Il est renouvelable par accord écrit des Parties, au plus tard {c.get('renewal_notice_days') or 30} jours avant l’échéance."
        else:
            end = 'Il prend fin de plein droit à son terme.'
        duration_text = f'Le contrat prend effet le {start} pour une durée de {duration}. {end}'
    else:
        duration_text = f'Le contrat prend effet le {start} pour une durée indéterminée. Chaque Partie peut y mettre fin dans les conditions de l’article 14.'
    b += [
        {'t': 'article', 'text': 'Article 3 – Durée'},
        {'t': 'p', 'text': duration_text},
        {'t': 'section', 'text': 'ENGAGEMENTS DES PARTIES'},
        {'t': 'article', 'text': 'Article 4 – Engagements de Soken’s Digital'},
        {'t': 'p', 'text': 'Soken’s Digital s’engage à :'},
    ]
    b += _text_blocks(c.get('provider_commitments')) or [{'t': 'li', 'text': '[engagements de Soken’s Digital]'}]
    b += [
        {'t': 'article', 'text': 'Article 5 – Engagements du Partenaire'},
        {'t': 'p', 'text': 'Le Partenaire s’engage à :'},
    ]
    b += _text_blocks(c.get('partner_commitments')) or [{'t': 'li', 'text': '[engagements du Partenaire]'}]
    b += [
        {'t': 'article', 'text': 'Article 6 – Engagements communs et suivi'},
        {'t': 'p', 'text': 'Les Parties coopèrent de bonne foi et se tiennent mutuellement informées de toute information utile au partenariat. Elles désignent chacune un référent chargé de son suivi et font le point au moins une fois par trimestre sur l’avancement des actions communes.'},
        {'t': 'article', 'text': 'Article 7 – Dispositions financières'},
    ]
    b += _text_blocks(c.get('financial_terms')) or [{'t': 'p', 'text': DEFAULT_FINANCIAL_TERMS}]

    if c.get('exclusivity'):
        exclusivity = 'Pendant toute la durée du contrat, chaque Partie s’interdit de conclure un partenariat ayant le même objet avec un concurrent direct de l’autre Partie, sauf accord écrit préalable de celle-ci.'
    else:
        exclusivity = 'Le présent partenariat est conclu sans exclusivité : chaque Partie reste libre de conclure d’autres partenariats, y compris dans le même domaine.'
    years = c.get('confidentiality_years') or 5
    b += [
        {'t': 'article', 'text': 'Article 8 – Exclusivité'},
        {'t': 'p', 'text': exclusivity},
        {'t': 'article', 'text': 'Article 9 – Communication et usage des marques'},
        {'t': 'p', 'text': 'Chaque Partie autorise l’autre à utiliser sa dénomination, sa marque et son logo pour communiquer sur le partenariat, sur tout support, pendant la durée du contrat. Toute communication est soumise à l’accord préalable de l’autre Partie et respecte sa charte graphique. Cette autorisation prend fin avec le contrat.'},
        {'t': 'article', 'text': 'Article 10 – Propriété intellectuelle'},
        {'t': 'p', 'text': 'Chaque Partie reste propriétaire de ses marques, logos, savoir-faire, outils et contenus préexistants. Les créations réalisées en commun dans le cadre du partenariat appartiennent conjointement aux Parties, sauf accord écrit contraire précisant leur répartition et leurs conditions d’exploitation.'},
        {'t': 'article', 'text': 'Article 11 – Confidentialité'},
        {'t': 'p', 'text': f'Chaque Partie s’engage à garder strictement confidentielles les informations de toute nature (techniques, commerciales, financières, personnelles) dont elle a connaissance du fait du contrat, et à ne les utiliser que pour son exécution. Cette obligation s’applique pendant toute la durée du contrat et pendant {years} ans après son terme.'},
        {'t': 'sub', 'text': 'Protection des données à caractère personnel'},
        {'t': 'p', 'text': 'Lorsque le partenariat implique le traitement de données à caractère personnel, chaque Partie s’engage à respecter la législation gabonaise en vigueur sur la protection de ces données, à ne les traiter que pour les finalités du partenariat, à en assurer la sécurité et à les restituer ou les détruire à la fin du contrat.'},
        {'t': 'article', 'text': 'Article 12 – Responsabilité'},
        {'t': 'p', 'text': 'Chaque Partie est seule responsable de l’exécution de ses propres engagements et des dommages qu’elle cause à l’autre Partie ou aux tiers. Aucune Partie ne répond des engagements pris par l’autre envers des tiers.'},
        {'t': 'article', 'text': 'Article 13 – Force majeure'},
        {'t': 'p', 'text': 'Aucune Partie n’est responsable de l’inexécution de ses obligations lorsqu’elle résulte d’un événement imprévisible, irrésistible et extérieur à sa volonté. La Partie concernée informe l’autre sans délai. Si l’événement dure plus de 30 jours, chaque Partie peut résilier le contrat par lettre recommandée, sans indemnité.'},
        {'t': 'article', 'text': 'Article 14 – Résiliation'},
        {'t': 'p', 'text': '**14.1 Pour manquement.** En cas de manquement grave d’une Partie à ses obligations, non réparé dans un délai de 15 jours après mise en demeure par lettre recommandée avec accusé de réception, l’autre Partie peut résilier le contrat de plein droit, sans préjudice de dommages et intérêts.'},
        {'t': 'p', 'text': '**14.2 Pour convenance.** Chaque Partie peut mettre fin au contrat, sans motif, moyennant un préavis écrit de 30 jours. Les actions engagées à la date de résiliation sont menées à leur terme, sauf accord contraire des Parties.'},
        {'t': 'article', 'text': 'Article 15 – Cession'},
        {'t': 'p', 'text': 'Le présent contrat est conclu en considération de la personne des Parties. Il ne peut être cédé ou transféré, en tout ou partie, sans l’accord écrit préalable de l’autre Partie.'},
        {'t': 'article', 'text': 'Article 16 – Intégralité et modification'},
        {'t': 'p', 'text': 'Le contrat et ses annexes expriment l’intégralité de l’accord des Parties et remplacent tout accord antérieur sur le même objet. Toute modification doit faire l’objet d’un avenant écrit signé des deux Parties.'},
        {'t': 'article', 'text': 'Article 17 – Loi applicable et règlement des litiges'},
        {'t': 'p', 'text': f'Le contrat est soumis au droit gabonais. Les Parties s’efforcent de régler à l’amiable tout différend relatif à sa formation, son interprétation ou son exécution, dans un délai de 30 jours à compter de la notification du différend. À défaut, le litige est soumis aux juridictions compétentes de {city}.'},
        {'t': 'article', 'text': 'Article 18 – Élection de domicile'},
        {'t': 'p', 'text': 'Pour l’exécution du contrat, les Parties font élection de domicile en leurs sièges ou adresses respectifs indiqués en tête des présentes.'},
        {'t': 'closing', 'text': f"Fait à {city}, le {_or(long_date(c.get('signing_date')), 'date')}, en deux exemplaires originaux, un pour chaque Partie."},
        {
            't': 'signatures',
            'left_label': 'Pour le Partenaire',
            'right_label': 'Pour Soken’s Digital',
            'client': (c.get('client_signatory') or '').strip(),
            'provider': (c.get('provider_signatory') or '').strip() or settings.get('provider_signatory') or '',
        },
    ]
    annex = _text_blocks(c.get('annex_specifications'))
    if annex:
        b.append({'t': 'annex', 'text': 'ANNEXE – Plan d’actions', 'break': True})
        b += annex
    for block in b:
        if 'text' in block:
            block['text'] = typography(block['text'])
    return b


def document_blocks(c: dict, settings: dict) -> list[dict]:
    """Blocs du document selon le type de contrat."""
    if c.get('contract_type') == 'PARTENARIAT':
        return partnership_blocks(c, settings)
    return contract_blocks(c, settings)


def document_title(contract_type: str) -> str:
    return 'Contrat de partenariat' if contract_type == 'PARTENARIAT' else 'Contrat de prestation de services'
