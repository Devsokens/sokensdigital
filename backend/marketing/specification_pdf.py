"""PDF du cahier des charges, joint à l'e-mail envoyé au client.

Même charte que le devis (bandeau à la couleur du document, logo blanc,
coordonnées de QuoteSettings) : titre, présentation, puis le tableau
Interface / Objectifs."""
from django.template.loader import render_to_string

from marketing.models import QuoteSettings
from marketing.quote_pdf import LOGO_PATH, _paragraphs


def build_specification_pdf(spec) -> bytes:
    """Rend le cahier des charges en PDF. Lève ImportError si WeasyPrint (ou
    sa lib native) est indisponible sur ce serveur."""
    from treasury.pdf import _require_weasyprint
    _require_weasyprint()
    from weasyprint import HTML

    return HTML(string=render_specification_html(spec)).write_pdf()


def render_specification_html(spec) -> str:
    """HTML du cahier des charges, séparé pour être testé sans WeasyPrint."""
    settings_obj = QuoteSettings.load()
    context = {
        'spec': spec,
        'settings': settings_obj,
        'accent': spec.document_color or '#123f91',
        'logo_uri': LOGO_PATH.as_uri() if LOGO_PATH.exists() else '',
        'type_label': spec.get_spec_type_display().lower(),
        'intro_paragraphs': _paragraphs(spec.intro_message),
        'description_paragraphs': _paragraphs(spec.description),
        'address_lines': (settings_obj.company_address or '').split('\n'),
        'lines': [
            {'interface': line.interface_name, 'objective_lines': (line.objective or '').split('\n')}
            for line in spec.lines.all().order_by('created_at')
        ],
    }
    return render_to_string('marketing/specification_pdf.html', context)


def specification_filename(spec) -> str:
    return f'Cahier-des-charges-{spec.spec_number}.pdf'
