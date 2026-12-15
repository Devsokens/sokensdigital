import io
from unittest.mock import Mock, patch

from django.core.cache import cache
from django.core.files.uploadedfile import SimpleUploadedFile
from django.test import TestCase
from django.utils import timezone
from PIL import Image
from rest_framework.test import APIClient, APITestCase

from decimal import Decimal

from core.constants import (
    ROLE_COMMERCIAL,
    ROLE_DEVELOPER,
    ROLE_PROJECT_MANAGER,
    ROLE_RESPONSABLE_MARKETING_COM,
    ROLE_SUPER_ADMIN,
)
from core.models import Role, User
from marketing.models import BlogPost, Lead, PageSection, Quote, QuoteLine, ShowcaseProject, SocialPost, Specification


def _give_role(user, name):
    role, _ = Role.objects.get_or_create(name=name)
    user.roles.add(role)
    return role


class PublicLeadCreateTests(APITestCase):
    def setUp(self):
        cache.clear()
        self.client = APIClient()

    def valid_payload(self, **overrides):
        payload = {
            'first_name': 'Ada',
            'last_name': 'Lovelace',
            'company_name': 'Analytical Engines Inc.',
            'email': 'ada@example.com',
            'phone': '+33612345678',
            'source': 'FORMULAIRE_CONTACT',
            'message': 'Intéressée par vos services.',
        }
        payload.update(overrides)
        return payload

    def test_public_can_create_lead(self):
        response = self.client.post('/api/v1/public/leads/', self.valid_payload(), format='json')
        self.assertEqual(response.status_code, 201)

    def test_site_vitrine_contact_form_payload(self):
        # Exactement ce qu'envoie le formulaire de la page Contact
        # (frontend/components/vitrine/contact-form.tsx) : pas d'entreprise,
        # numéro gabonais au format national, besoin choisi en tête du message.
        payload = {
            'first_name': 'Awa',
            'last_name': 'Ndong',
            'email': 'awa@example.com',
            'phone': '060 00 13 33',
            'message': 'Besoin : Application mobile\n\nUne app pour nos livreurs.',
            'source': 'FORMULAIRE_CONTACT',
        }
        response = self.client.post('/api/v1/public/leads/', payload, format='json')
        self.assertEqual(response.status_code, 201)
        self.assertTrue(response.json()['tracking_reference'])
        lead = Lead.objects.get(email='awa@example.com')
        self.assertEqual(lead.source, 'FORMULAIRE_CONTACT')
        self.assertTrue(lead.message.startswith('Besoin : Application mobile'))
        # Téléphone facultatif côté formulaire.
        payload.update(email='sans-tel@example.com', phone='')
        self.assertEqual(self.client.post('/api/v1/public/leads/', payload, format='json').status_code, 201)

    def test_public_can_set_estimated_value(self):
        # The "Démarrer un projet" wizard's Budget field — unlike
        # status/qualification_score, this one IS meant to be settable
        # from the public form so the weighted-pipeline dashboard metric
        # reflects organic web leads.
        response = self.client.post('/api/v1/public/leads/', self.valid_payload(estimated_value='5000'), format='json')
        self.assertEqual(response.status_code, 201)
        lead = Lead.objects.get(email='ada@example.com')
        self.assertEqual(str(lead.estimated_value), '5000.00')
        self.assertEqual(Lead.objects.count(), 1)
        self.assertEqual(Lead.objects.first().status, 'NOUVEAU')

    def test_public_cannot_set_status_or_assignment(self):
        response = self.client.post(
            '/api/v1/public/leads/',
            self.valid_payload(status='CONVERTI', qualification_score=100),
            format='json',
        )
        self.assertEqual(response.status_code, 201)
        lead = Lead.objects.first()
        self.assertEqual(lead.status, 'NOUVEAU')
        self.assertEqual(lead.qualification_score, 0)

    def test_rate_limit_blocks_after_three_per_minute(self):
        for _ in range(3):
            response = self.client.post('/api/v1/public/leads/', self.valid_payload(), format='json')
            self.assertEqual(response.status_code, 201)
        response = self.client.post('/api/v1/public/leads/', self.valid_payload(), format='json')
        self.assertEqual(response.status_code, 429)

    def test_rate_limit_is_per_ip(self):
        for _ in range(3):
            self.client.post('/api/v1/public/leads/', self.valid_payload(), format='json', REMOTE_ADDR='1.1.1.1')
        blocked = self.client.post('/api/v1/public/leads/', self.valid_payload(), format='json', REMOTE_ADDR='1.1.1.1')
        self.assertEqual(blocked.status_code, 429)
        still_ok = self.client.post('/api/v1/public/leads/', self.valid_payload(), format='json', REMOTE_ADDR='2.2.2.2')
        self.assertEqual(still_ok.status_code, 201)

    def test_spoofed_x_forwarded_for_does_not_bypass_the_rate_limit(self):
        # Pentest du 24/09/2026 : get_client_ip() lisait la PREMIÈRE entrée
        # de X-Forwarded-For — entièrement fournie par le client — ce qui
        # suffisait à contourner toute limite en changeant cette valeur à
        # chaque appel. Même IP physique (REMOTE_ADDR), en-tête différent.
        for i in range(3):
            response = self.client.post(
                '/api/v1/public/leads/', self.valid_payload(), format='json',
                REMOTE_ADDR='6.6.6.6', HTTP_X_FORWARDED_FOR=f'10.0.0.{i}',
            )
            self.assertEqual(response.status_code, 201)
        blocked = self.client.post(
            '/api/v1/public/leads/', self.valid_payload(), format='json',
            REMOTE_ADDR='6.6.6.6', HTTP_X_FORWARDED_FOR='10.0.0.99',
        )
        self.assertEqual(blocked.status_code, 429)

    def test_cf_connecting_ip_is_trusted_over_x_forwarded_for(self):
        # CF-Connecting-IP est posé par Cloudflare lui-même à partir de la
        # vraie connexion TCP — un client ne peut pas l'écraser (Cloudflare
        # remplace toute valeur envoyée par le client avant que Django ne la
        # voie). C'est donc lui, pas X-Forwarded-For, qui doit décider.
        for i in range(3):
            response = self.client.post(
                '/api/v1/public/leads/', self.valid_payload(), format='json',
                HTTP_CF_CONNECTING_IP='7.7.7.7', HTTP_X_FORWARDED_FOR=f'10.0.0.{i}',
            )
            self.assertEqual(response.status_code, 201)
        blocked = self.client.post(
            '/api/v1/public/leads/', self.valid_payload(), format='json',
            HTTP_CF_CONNECTING_IP='7.7.7.7', HTTP_X_FORWARDED_FOR='10.0.0.99',
        )
        self.assertEqual(blocked.status_code, 429)

    @patch('marketing.ratelimit.cache.incr', side_effect=ConnectionError('Redis unreachable'))
    def test_submission_still_works_if_cache_backend_is_down(self, mock_incr):
        # is_rate_limited() must fail open — a cache/Redis outage should
        # never take down the whole public form with a 500.
        response = self.client.post('/api/v1/public/leads/', self.valid_payload(), format='json')
        self.assertEqual(response.status_code, 201)


class LeadViewSetTests(APITestCase):
    def setUp(self):
        cache.clear()
        self.marketing_user = User.objects.create(email='marketing@sokensdigital.com', first_name='Marketing')
        _give_role(self.marketing_user, ROLE_RESPONSABLE_MARKETING_COM)

        self.commercial_a = User.objects.create(email='commercial-a@sokensdigital.com', first_name='CommercialA')
        _give_role(self.commercial_a, ROLE_COMMERCIAL)

        self.commercial_b = User.objects.create(email='commercial-b@sokensdigital.com', first_name='CommercialB')
        _give_role(self.commercial_b, ROLE_COMMERCIAL)

        self.outsider = User.objects.create(email='dev@sokensdigital.com', first_name='Dev')
        _give_role(self.outsider, ROLE_DEVELOPER)

        self.lead_a = Lead.objects.create(
            first_name='Ada', last_name='Lovelace', email='ada@example.com',
            source='SITE_WEB', assigned_to=self.commercial_a,
        )
        self.lead_b = Lead.objects.create(
            first_name='Grace', last_name='Hopper', email='grace@example.com',
            source='SITE_WEB', assigned_to=self.commercial_b,
        )

        self.client_marketing = APIClient()
        self.client_marketing.force_authenticate(user=self.marketing_user)

        self.client_commercial_a = APIClient()
        self.client_commercial_a.force_authenticate(user=self.commercial_a)

        self.client_outsider = APIClient()
        self.client_outsider.force_authenticate(user=self.outsider)

    def test_marketing_sees_all_leads(self):
        ids = [l['id'] for l in self.client_marketing.get('/api/v1/marketing/leads/').json()['results']]
        self.assertIn(str(self.lead_a.id), ids)
        self.assertIn(str(self.lead_b.id), ids)

    def test_commercial_sees_only_own_leads(self):
        ids = [l['id'] for l in self.client_commercial_a.get('/api/v1/marketing/leads/').json()['results']]
        self.assertEqual(ids, [str(self.lead_a.id)])

    def test_outsider_forbidden(self):
        response = self.client_outsider.get('/api/v1/marketing/leads/')
        self.assertEqual(response.status_code, 403)

    def test_commercial_cannot_access_other_commercials_lead(self):
        response = self.client_commercial_a.get(f'/api/v1/marketing/leads/{self.lead_b.id}/')
        self.assertEqual(response.status_code, 404)

    def test_marketing_can_qualify_and_reassign(self):
        response = self.client_marketing.patch(
            f'/api/v1/marketing/leads/{self.lead_a.id}/',
            {'status': 'QUALIFIE', 'qualification_score': 80, 'assigned_to_id': str(self.commercial_b.id)},
            format='json',
        )
        self.assertEqual(response.status_code, 200)
        self.lead_a.refresh_from_db()
        self.assertEqual(self.lead_a.status, 'QUALIFIE')
        self.assertEqual(self.lead_a.qualification_score, 80)
        self.assertEqual(self.lead_a.assigned_to_id, self.commercial_b.id)

    def test_invalid_qualification_score_rejected(self):
        response = self.client_marketing.patch(
            f'/api/v1/marketing/leads/{self.lead_a.id}/',
            {'qualification_score': 150},
            format='json',
        )
        self.assertEqual(response.status_code, 400)


class BlogPostViewSetTests(APITestCase):
    def setUp(self):
        self.marketing_user = User.objects.create(email='marketing@sokensdigital.com', first_name='Marketing')
        _give_role(self.marketing_user, ROLE_RESPONSABLE_MARKETING_COM)

        self.outsider = User.objects.create(email='dev@sokensdigital.com', first_name='Dev')
        _give_role(self.outsider, ROLE_DEVELOPER)

        self.client_marketing = APIClient()
        self.client_marketing.force_authenticate(user=self.marketing_user)

        self.client_outsider = APIClient()
        self.client_outsider.force_authenticate(user=self.outsider)

        self.draft_payload = {
            'title': "L'avenir de la Cyber-Sécurité",
            'content': '<p>Bonjour le monde.</p>',
            'cover_image': '',
        }

    def test_marketing_can_create_draft(self):
        response = self.client_marketing.post('/api/v1/marketing/cms/blog/', self.draft_payload, format='json')
        self.assertEqual(response.status_code, 201)
        post = BlogPost.objects.get(slug='lavenir-de-la-cyber-securite')
        self.assertEqual(post.author, self.marketing_user)
        self.assertEqual(post.status, 'BROUILLON')
        self.assertIsNone(post.published_at)

    def test_publishing_sets_published_at(self):
        post = BlogPost.objects.create(title='Test', content='')
        response = self.client_marketing.patch(
            f'/api/v1/marketing/cms/blog/{post.id}/', {'status': 'PUBLIE'}, format='json',
        )
        self.assertEqual(response.status_code, 200)
        post.refresh_from_db()
        self.assertEqual(post.status, 'PUBLIE')
        self.assertIsNotNone(post.published_at)

    def test_outsider_cannot_manage_cms(self):
        response = self.client_outsider.post('/api/v1/marketing/cms/blog/', self.draft_payload, format='json')
        self.assertEqual(response.status_code, 403)

    def test_public_list_only_shows_published(self):
        BlogPost.objects.create(title='Brouillon Titre Unique', status='BROUILLON', content='')
        published = BlogPost.objects.create(title='Publié Titre Unique', status='PUBLIE', content='')

        anon = APIClient()
        response = anon.get('/api/v1/public/cms/blog/')
        self.assertEqual(response.status_code, 200)
        slugs = [p['slug'] for p in response.json()['results']]
        self.assertIn(published.slug, slugs)
        self.assertNotIn('brouillon-titre-unique', slugs)

    def test_public_detail_404s_on_draft(self):
        draft = BlogPost.objects.create(title='Brouillon', status='BROUILLON', content='')
        anon = APIClient()
        response = anon.get(f'/api/v1/public/cms/blog/{draft.slug}/')
        self.assertEqual(response.status_code, 404)

    def test_public_detail_returns_published_post_content(self):
        post = BlogPost.objects.create(title='Publié', status='PUBLIE', content='<p>Salut</p>')
        anon = APIClient()
        response = anon.get(f'/api/v1/public/cms/blog/{post.slug}/')
        self.assertEqual(response.status_code, 200)
        self.assertEqual(response.json()['content'], '<p>Salut</p>')


class ShowcaseProjectViewSetTests(APITestCase):
    def setUp(self):
        self.marketing_user = User.objects.create(email='marketing@sokensdigital.com', first_name='Marketing')
        _give_role(self.marketing_user, ROLE_RESPONSABLE_MARKETING_COM)

        self.outsider = User.objects.create(email='dev@sokensdigital.com', first_name='Dev')
        _give_role(self.outsider, ROLE_DEVELOPER)

        self.client_marketing = APIClient()
        self.client_marketing.force_authenticate(user=self.marketing_user)

        self.client_outsider = APIClient()
        self.client_outsider.force_authenticate(user=self.outsider)

        self.payload = {
            'category': 'FINTECH', 'sector': 'Fintech', 'type': 'Sécurité',
            'title': 'Test Project', 'description': 'Une description.',
            'visual_icon': 'shield-check', 'technologies': ['Rust'],
            'stats': [{'value': '99%', 'label': 'Uptime'}],
            'solution_points': ['Point A'],
        }

    def test_marketing_can_create_project(self):
        response = self.client_marketing.post('/api/v1/marketing/cms/showcase-projects/', self.payload, format='json')
        self.assertEqual(response.status_code, 201)
        project = ShowcaseProject.objects.get(slug='test-project')
        self.assertTrue(project.is_active)

    def test_new_project_appends_to_end_of_order_regardless_of_payload(self):
        # The seed data migration already has 7 projects at order 0-6.
        response = self.client_marketing.post(
            '/api/v1/marketing/cms/showcase-projects/', {**self.payload, 'order': 0}, format='json',
        )
        self.assertEqual(response.status_code, 201)
        project = ShowcaseProject.objects.get(slug='test-project')
        self.assertEqual(project.order, 7)

    def test_outsider_cannot_manage_projects(self):
        response = self.client_outsider.post('/api/v1/marketing/cms/showcase-projects/', self.payload, format='json')
        self.assertEqual(response.status_code, 403)

    def test_marketing_can_update_project(self):
        project = ShowcaseProject.objects.create(title='Original Titre Unique', **{k: v for k, v in self.payload.items() if k != 'title'})
        response = self.client_marketing.patch(
            f'/api/v1/marketing/cms/showcase-projects/{project.id}/', {'title': 'Updated', 'is_active': False}, format='json',
        )
        self.assertEqual(response.status_code, 200)
        project.refresh_from_db()
        self.assertEqual(project.title, 'Updated')
        self.assertFalse(project.is_active)
        # slug stays stable — only auto-derived once, on first save.
        self.assertEqual(project.slug, 'original-titre-unique')

    def test_communication_project_details_are_cleaned_and_public(self):
        payload = {
            **self.payload, 'title': 'Campagne Comm', 'project_kind': 'COMMUNICATION',
            'communication': {
                'networks': ['Facebook', 'Instagram', '  '], 'formula': 'Pro',
                'deliverables': ['48 | publications'], 'unknown': 'ignoré',
            },
        }
        response = self.client_marketing.post('/api/v1/marketing/cms/showcase-projects/', payload, format='json')
        self.assertEqual(response.status_code, 201)
        project = ShowcaseProject.objects.get(slug='campagne-comm')
        self.assertEqual(project.project_kind, 'COMMUNICATION')
        self.assertEqual(project.communication, {
            'formula': 'Pro', 'networks': ['Facebook', 'Instagram'], 'deliverables': ['48 | publications'],
        })
        public = APIClient().get('/api/v1/public/showcase-projects/campagne-comm/')
        self.assertEqual(public.status_code, 200)
        self.assertEqual(public.data['project_kind'], 'COMMUNICATION')
        self.assertEqual(public.data['communication']['networks'], ['Facebook', 'Instagram'])

    def test_communication_post_link_must_be_http(self):
        response = self.client_marketing.post(
            '/api/v1/marketing/cms/showcase-projects/',
            {**self.payload, 'communication': {'posts': ['Instagram | javascript:alert(1) | x']}}, format='json',
        )
        self.assertEqual(response.status_code, 400)

    def test_communication_must_be_an_object(self):
        response = self.client_marketing.post(
            '/api/v1/marketing/cms/showcase-projects/', {**self.payload, 'communication': ['x']}, format='json',
        )
        self.assertEqual(response.status_code, 400)

    def test_public_list_only_shows_active(self):
        ShowcaseProject.objects.create(title='Inactif Titre Unique', is_active=False, **{k: v for k, v in self.payload.items() if k != 'title'})
        active = ShowcaseProject.objects.create(title='Actif Titre Unique', **{k: v for k, v in self.payload.items() if k != 'title'})

        anon = APIClient()
        response = anon.get('/api/v1/public/showcase-projects/')
        self.assertEqual(response.status_code, 200)
        slugs = [p['slug'] for p in response.json()]
        self.assertIn(active.slug, slugs)
        self.assertNotIn('inactif-titre-unique', slugs)

    def test_public_detail_404s_on_inactive(self):
        inactive = ShowcaseProject.objects.create(title='Inactif', is_active=False, **{k: v for k, v in self.payload.items() if k != 'title'})
        anon = APIClient()
        response = anon.get(f'/api/v1/public/showcase-projects/{inactive.slug}/')
        self.assertEqual(response.status_code, 404)

    def test_public_detail_returns_full_case_study(self):
        project = ShowcaseProject.objects.create(title='Actif', **{k: v for k, v in self.payload.items() if k != 'title'})
        anon = APIClient()
        response = anon.get(f'/api/v1/public/showcase-projects/{project.slug}/')
        self.assertEqual(response.status_code, 200)
        data = response.json()
        self.assertEqual(data['solution_points'], ['Point A'])
        self.assertNotIn('id', data)
        self.assertNotIn('is_active', data)


class SocialPostViewSetTests(APITestCase):
    def setUp(self):
        self.marketing_user = User.objects.create(email='marketing@sokensdigital.com', first_name='Marketing')
        _give_role(self.marketing_user, ROLE_RESPONSABLE_MARKETING_COM)

        self.commercial = User.objects.create(email='commercial@sokensdigital.com', first_name='Commercial')
        _give_role(self.commercial, ROLE_COMMERCIAL)

        self.outsider = User.objects.create(email='dev@sokensdigital.com', first_name='Dev')
        _give_role(self.outsider, ROLE_DEVELOPER)

        self.client_marketing = APIClient()
        self.client_marketing.force_authenticate(user=self.marketing_user)

        self.client_commercial = APIClient()
        self.client_commercial.force_authenticate(user=self.commercial)

        self.client_outsider = APIClient()
        self.client_outsider.force_authenticate(user=self.outsider)

    def payload(self, **overrides):
        data = {
            'title': 'Annonce', 'content': 'Contenu du post.', 'platform': 'FACEBOOK',
            'image_path': 'https://example.com/cover.jpg',
        }
        data.update(overrides)
        return data

    def test_marketing_can_create_and_it_starts_as_draft(self):
        response = self.client_marketing.post('/api/v1/marketing/social-posts/', self.payload(), format='json')
        self.assertEqual(response.status_code, 201)
        self.assertEqual(response.json()['status'], 'BROUILLON')

    def test_commercial_can_create_draft(self):
        response = self.client_commercial.post('/api/v1/marketing/social-posts/', self.payload(), format='json')
        self.assertEqual(response.status_code, 201)

    def test_commercial_cannot_force_scheduled_status(self):
        response = self.client_commercial.post(
            '/api/v1/marketing/social-posts/', self.payload(status='PROGRAMME'), format='json',
        )
        self.assertEqual(response.status_code, 400)

    def test_outsider_forbidden(self):
        response = self.client_outsider.post('/api/v1/marketing/social-posts/', self.payload(), format='json')
        self.assertEqual(response.status_code, 403)

    def test_post_without_image_rejected(self):
        response = self.client_marketing.post(
            '/api/v1/marketing/social-posts/', self.payload(image_path=''), format='json',
        )
        self.assertEqual(response.status_code, 400)

    def test_marketing_can_schedule_post_with_date(self):
        post = SocialPost.objects.create(
            title='T', content='C', platform='FACEBOOK', author=self.marketing_user,
            image_path='https://example.com/cover.jpg',
        )
        response = self.client_marketing.patch(
            f'/api/v1/marketing/social-posts/{post.id}/', {'scheduled_at': '2026-08-01T10:00:00Z'}, format='json',
        )
        self.assertEqual(response.status_code, 200)
        response = self.client_marketing.post(f'/api/v1/marketing/social-posts/{post.id}/schedule/')
        self.assertEqual(response.status_code, 200)
        self.assertEqual(response.json()['status'], 'PROGRAMME')

    def test_cannot_schedule_without_date(self):
        post = SocialPost.objects.create(title='T', content='C', platform='FACEBOOK', author=self.marketing_user)
        response = self.client_marketing.post(f'/api/v1/marketing/social-posts/{post.id}/schedule/')
        self.assertEqual(response.status_code, 400)

    def test_commercial_cannot_schedule(self):
        post = SocialPost.objects.create(
            title='T', content='C', platform='FACEBOOK', author=self.commercial,
            scheduled_at='2026-08-01T10:00:00Z',
        )
        response = self.client_commercial.post(f'/api/v1/marketing/social-posts/{post.id}/schedule/')
        self.assertEqual(response.status_code, 403)

    def test_marketing_can_cancel_scheduled_post(self):
        post = SocialPost.objects.create(
            title='T', content='C', platform='FACEBOOK', author=self.marketing_user,
            status='PROGRAMME', scheduled_at='2026-08-01T10:00:00Z',
        )
        response = self.client_marketing.post(f'/api/v1/marketing/social-posts/{post.id}/cancel/')
        self.assertEqual(response.status_code, 200)
        self.assertEqual(response.json()['status'], 'ANNULE')

    def test_commercial_sees_only_own_posts(self):
        own = SocialPost.objects.create(title='Mine', content='C', platform='FACEBOOK', author=self.commercial)
        SocialPost.objects.create(title='Other', content='C', platform='FACEBOOK', author=self.marketing_user)
        ids = [p['id'] for p in self.client_commercial.get('/api/v1/marketing/social-posts/').json()['results']]
        self.assertEqual(ids, [str(own.id)])


class MarketingDashboardTests(APITestCase):
    def setUp(self):
        self.marketing_user = User.objects.create(email='marketing@sokensdigital.com', first_name='Marketing')
        _give_role(self.marketing_user, ROLE_RESPONSABLE_MARKETING_COM)

        self.commercial = User.objects.create(email='commercial@sokensdigital.com', first_name='Commercial')
        _give_role(self.commercial, ROLE_COMMERCIAL)

        self.outsider = User.objects.create(email='dev@sokensdigital.com', first_name='Dev')
        _give_role(self.outsider, ROLE_DEVELOPER)

        Lead.objects.create(
            first_name='Ada', last_name='Lovelace', email='ada@example.com', source='SITE_WEB',
            status='QUALIFIE', qualification_score=50, estimated_value=Decimal('10000'),
            assigned_to=self.commercial,
        )
        Lead.objects.create(
            first_name='Grace', last_name='Hopper', email='grace@example.com', source='SITE_WEB',
            status='PERDU', qualification_score=90, estimated_value=Decimal('99999'),
        )

        self.client_marketing = APIClient()
        self.client_marketing.force_authenticate(user=self.marketing_user)

        self.client_commercial = APIClient()
        self.client_commercial.force_authenticate(user=self.commercial)

        self.client_outsider = APIClient()
        self.client_outsider.force_authenticate(user=self.outsider)

    def test_weighted_pipeline_excludes_closed_leads(self):
        response = self.client_marketing.get('/api/v1/marketing/dashboard/')
        self.assertEqual(response.status_code, 200)
        # 10000 * 50/100 = 5000.00 — the PERDU lead is excluded entirely.
        self.assertEqual(response.json()['weighted_pipeline'], '5000.00')

    def test_commercial_scoped_to_own_leads(self):
        response = self.client_commercial.get('/api/v1/marketing/dashboard/')
        self.assertEqual(response.status_code, 200)
        self.assertEqual(response.json()['total_leads'], 1)

    def test_outsider_forbidden(self):
        response = self.client_outsider.get('/api/v1/marketing/dashboard/')
        self.assertEqual(response.status_code, 403)

    def test_super_admin_sees_all_leads(self):
        """Regression: marketing_dashboard() used to omit ROLE_SUPER_ADMIN
        from its own gate and scoping, despite its docstring promising
        Super-Admin the same unscoped view as Responsable Marketing & Communication."""
        super_admin = User.objects.create(email='super-dash@sokensdigital.com', first_name='Super')
        _give_role(super_admin, ROLE_SUPER_ADMIN)
        client = APIClient()
        client.force_authenticate(user=super_admin)
        response = client.get('/api/v1/marketing/dashboard/')
        self.assertEqual(response.status_code, 200)
        self.assertEqual(response.json()['total_leads'], 2)

    def test_conversion_rate_computed(self):
        Lead.objects.create(
            first_name='Alan', last_name='Turing', email='alan@example.com', source='SITE_WEB',
            status='CONVERTI', qualification_score=100, estimated_value=Decimal('5000'),
        )
        response = self.client_marketing.get('/api/v1/marketing/dashboard/')
        # 1 converted out of 3 leads total = 33.3%
        self.assertEqual(response.json()['conversion_rate'], '33.3')

    def test_leads_over_time_is_30_day_zero_filled_series(self):
        response = self.client_marketing.get('/api/v1/marketing/dashboard/')
        series = response.json()['leads_over_time']
        self.assertEqual(len(series), 30)
        self.assertEqual(series[-1]['date'], timezone.now().date().isoformat())
        # Both seed leads were created "today" by create() — should show up
        # on the last day of the series.
        self.assertEqual(series[-1]['count'], 2)


class QuoteViewSetTests(APITestCase):
    def setUp(self):
        self.commercial_a = User.objects.create(email='commercial-a@sokensdigital.com', first_name='CommercialA')
        _give_role(self.commercial_a, ROLE_COMMERCIAL)

        self.commercial_b = User.objects.create(email='commercial-b@sokensdigital.com', first_name='CommercialB')
        _give_role(self.commercial_b, ROLE_COMMERCIAL)

        self.chef_projet = User.objects.create(email='chef@sokensdigital.com', first_name='Chef')
        _give_role(self.chef_projet, ROLE_PROJECT_MANAGER)

        self.super_admin = User.objects.create(email='super@sokensdigital.com', first_name='Super')
        _give_role(self.super_admin, ROLE_SUPER_ADMIN)

        self.outsider = User.objects.create(email='dev@sokensdigital.com', first_name='Dev')
        _give_role(self.outsider, ROLE_DEVELOPER)

        self.client_a = APIClient()
        self.client_a.force_authenticate(user=self.commercial_a)

        self.client_b = APIClient()
        self.client_b.force_authenticate(user=self.commercial_b)

        self.client_chef = APIClient()
        self.client_chef.force_authenticate(user=self.chef_projet)

        self.client_super = APIClient()
        self.client_super.force_authenticate(user=self.super_admin)

        self.client_outsider = APIClient()
        self.client_outsider.force_authenticate(user=self.outsider)

    def payload(self, **overrides):
        data = {
            'lines': [
                {'service_title': 'Développement app', 'quantity': '10', 'unit_price': '500.00'},
                {'service_title': 'Design UI', 'quantity': '5', 'unit_price': '200.00'},
            ],
        }
        data.update(overrides)
        return data

    def test_commercial_can_create_quote_with_computed_totals(self):
        response = self.client_a.post('/api/v1/marketing/quotes/', self.payload(), format='json')
        self.assertEqual(response.status_code, 201)
        body = response.json()
        self.assertEqual(body['status'], 'BROUILLON')
        # 10*500 + 5*200 = 6000 HT, MTTC = 6000 + CSS 1 % = 6060.00 ;
        # TPS 18 % du MTTC (1090.80) retenue par le client : net 4969.20.
        self.assertEqual(body['total_ht'], '6000.00')
        self.assertEqual(body['total_ttc'], '6060.00')
        self.assertEqual(body['net_to_pay'], '4969.20')
        self.assertTrue(body['quote_number'].startswith('DEV-'))

    def test_outsider_forbidden(self):
        response = self.client_outsider.post('/api/v1/marketing/quotes/', self.payload(), format='json')
        self.assertEqual(response.status_code, 403)

    def test_chef_de_projet_can_read_but_not_create(self):
        quote = Quote.objects.create(created_by=self.commercial_a)
        response = self.client_chef.get(f'/api/v1/marketing/quotes/{quote.id}/')
        self.assertEqual(response.status_code, 200)
        response = self.client_chef.post('/api/v1/marketing/quotes/', self.payload(), format='json')
        self.assertEqual(response.status_code, 403)

    def test_commercial_sees_only_own_quotes(self):
        own = Quote.objects.create(created_by=self.commercial_a)
        Quote.objects.create(created_by=self.commercial_b)
        ids = [q['id'] for q in self.client_a.get('/api/v1/marketing/quotes/').json()['results']]
        self.assertEqual(ids, [str(own.id)])

    def test_commercial_cannot_access_other_commercials_quote(self):
        other = Quote.objects.create(created_by=self.commercial_b)
        response = self.client_a.get(f'/api/v1/marketing/quotes/{other.id}/')
        self.assertEqual(response.status_code, 404)  # filtered out of queryset — doesn't leak existence

    def test_super_admin_sees_all_quotes(self):
        Quote.objects.create(created_by=self.commercial_a)
        Quote.objects.create(created_by=self.commercial_b)
        response = self.client_super.get('/api/v1/marketing/quotes/')
        self.assertEqual(response.json()['count'], 2)

    def test_send_requires_at_least_one_line(self):
        response = self.client_a.post('/api/v1/marketing/quotes/', {'lines': []}, format='json')
        quote_id = response.json()['id']
        send_response = self.client_a.post(f'/api/v1/marketing/quotes/{quote_id}/send/')
        self.assertEqual(send_response.status_code, 400)

    def test_owner_can_still_edit_after_sending(self):
        """The owning department can always edit and update a quote,
        whatever its status — no more BROUILLON-only lock."""
        create_response = self.client_a.post('/api/v1/marketing/quotes/', self.payload(), format='json')
        quote_id = create_response.json()['id']

        send_response = self.client_a.post(f'/api/v1/marketing/quotes/{quote_id}/send/')
        self.assertEqual(send_response.status_code, 200)
        self.assertEqual(send_response.json()['status'], 'ENVOYE')

        edit_response = self.client_a.patch(
            f'/api/v1/marketing/quotes/{quote_id}/', {'discount_amount': '100'}, format='json',
        )
        self.assertEqual(edit_response.status_code, 200)
        self.assertEqual(edit_response.json()['discount_amount'], '100.00')

    def test_marketing_can_edit_any_quote_including_other_commercials(self):
        marketing_user = User.objects.create(email='marketing-devis@sokensdigital.com', first_name='Marketing')
        _give_role(marketing_user, ROLE_RESPONSABLE_MARKETING_COM)
        client_marketing = APIClient()
        client_marketing.force_authenticate(user=marketing_user)

        create_response = self.client_a.post('/api/v1/marketing/quotes/', self.payload(), format='json')
        quote_id = create_response.json()['id']

        response = client_marketing.patch(
            f'/api/v1/marketing/quotes/{quote_id}/', {'discount_amount': '50'}, format='json',
        )
        self.assertEqual(response.status_code, 200)

    def test_commercial_still_cannot_edit_another_commercials_quote(self):
        create_response = self.client_a.post('/api/v1/marketing/quotes/', self.payload(), format='json')
        quote_id = create_response.json()['id']
        response = self.client_b.patch(
            f'/api/v1/marketing/quotes/{quote_id}/', {'discount_amount': '50'}, format='json',
        )
        # 404, not 403 — get_queryset() already scopes a Commercial-only
        # user to their own quotes, so another commercial's quote is
        # filtered out before the object-permission check even runs
        # (same reasoning as test_commercial_cannot_access_other_commercials_quote).
        self.assertEqual(response.status_code, 404)

    def test_clone_creates_new_editable_version(self):
        create_response = self.client_a.post('/api/v1/marketing/quotes/', self.payload(), format='json')
        quote_id = create_response.json()['id']
        self.client_a.post(f'/api/v1/marketing/quotes/{quote_id}/send/')

        clone_response = self.client_a.post(f'/api/v1/marketing/quotes/{quote_id}/clone/')
        self.assertEqual(clone_response.status_code, 201)
        cloned = clone_response.json()
        self.assertEqual(cloned['status'], 'BROUILLON')
        self.assertEqual(cloned['version'], 2)
        self.assertEqual(cloned['total_ht'], '6000.00')
        self.assertEqual(len(cloned['lines']), 2)

    def test_public_tracking_records_opened_at_once(self):
        create_response = self.client_a.post('/api/v1/marketing/quotes/', self.payload(), format='json')
        quote_id = create_response.json()['id']
        quote = Quote.objects.get(id=quote_id)
        self.assertIsNone(quote.opened_at)

        anon = APIClient()
        response = anon.get(f'/api/v1/public/quotes/track/{quote.tracking_token}/')
        self.assertEqual(response.status_code, 200)
        quote.refresh_from_db()
        first_open = quote.opened_at
        self.assertIsNotNone(first_open)

        anon.get(f'/api/v1/public/quotes/track/{quote.tracking_token}/')
        quote.refresh_from_db()
        self.assertEqual(quote.opened_at, first_open)  # unchanged on second view

    def test_public_tracking_hides_internal_fields(self):
        create_response = self.client_a.post('/api/v1/marketing/quotes/', self.payload(), format='json')
        quote = Quote.objects.get(id=create_response.json()['id'])
        anon = APIClient()
        body = anon.get(f'/api/v1/public/quotes/track/{quote.tracking_token}/').json()
        self.assertNotIn('created_by', body)
        self.assertNotIn('tracking_token', body)

    def test_new_quote_copies_default_payment_terms_from_settings(self):
        # 0021_seed_quote_settings already seeded default_payment_terms.
        response = self.client_a.post('/api/v1/marketing/quotes/', self.payload(), format='json')
        self.assertEqual(response.status_code, 201)
        terms = response.json()['payment_terms']
        self.assertEqual(len(terms), 3)
        self.assertEqual(terms[0]['label'], 'Acompte à la commande')

    def test_custom_payment_terms_override_the_default(self):
        response = self.client_a.post(
            '/api/v1/marketing/quotes/',
            self.payload(payment_terms=[{'label': 'Comptant', 'percentage': 100}]),
            format='json',
        )
        self.assertEqual(response.status_code, 201)
        self.assertEqual(response.json()['payment_terms'], [{'label': 'Comptant', 'percentage': 100}])

    def test_line_amount_label_and_description_round_trip(self):
        response = self.client_a.post(
            '/api/v1/marketing/quotes/',
            self.payload(lines=[
                {'service_title': 'Formation', 'description': 'Séance d\'accompagnement.', 'quantity': '1', 'unit_price': '0', 'amount_label': 'Offert'},
            ]),
            format='json',
        )
        self.assertEqual(response.status_code, 201)
        line = response.json()['lines'][0]
        self.assertEqual(line['amount_label'], 'Offert')
        self.assertEqual(line['description'], "Séance d'accompagnement.")

    def _accepted_quote(self):
        create_response = self.client_a.post('/api/v1/marketing/quotes/', self.payload(), format='json')
        quote = Quote.objects.get(id=create_response.json()['id'])
        quote.status = Quote.Status.ACCEPTE
        quote.save(update_fields=['status'])
        return quote

    def test_convert_accepted_quote_to_invoice(self):
        quote = self._accepted_quote()
        response = self.client_a.post(f'/api/v1/marketing/quotes/{quote.id}/convert-to-invoice/')
        self.assertEqual(response.status_code, 201)
        body = response.json()
        self.assertEqual(body['quote'], str(quote.id))
        self.assertEqual(body['amount_ht'], '6000.00')
        self.assertTrue(body['invoice_number'].startswith('FAC-'))

    def test_cannot_convert_a_draft_quote(self):
        create_response = self.client_a.post('/api/v1/marketing/quotes/', self.payload(), format='json')
        quote_id = create_response.json()['id']
        response = self.client_a.post(f'/api/v1/marketing/quotes/{quote_id}/convert-to-invoice/')
        self.assertEqual(response.status_code, 400)

    def test_cannot_convert_twice(self):
        quote = self._accepted_quote()
        self.client_a.post(f'/api/v1/marketing/quotes/{quote.id}/convert-to-invoice/')
        response = self.client_a.post(f'/api/v1/marketing/quotes/{quote.id}/convert-to-invoice/')
        self.assertEqual(response.status_code, 400)

    def test_outsider_cannot_convert(self):
        quote = self._accepted_quote()
        response = self.client_outsider.post(f'/api/v1/marketing/quotes/{quote.id}/convert-to-invoice/')
        self.assertEqual(response.status_code, 403)


def _signature_data_url() -> str:
    import base64
    buffer = io.BytesIO()
    Image.new('RGBA', (10, 10), color=(0, 0, 0, 0)).save(buffer, format='PNG')
    return 'data:image/png;base64,' + base64.b64encode(buffer.getvalue()).decode()


class PublicQuoteAcceptViewTests(APITestCase):
    def setUp(self):
        cache.clear()
        self.commercial = User.objects.create(email='commercial-accept@sokensdigital.com', first_name='Commercial')
        _give_role(self.commercial, ROLE_COMMERCIAL)
        self.quote = Quote.objects.create(
            created_by=self.commercial, client_name='Client X', status=Quote.Status.ENVOYE,
        )

    @patch('core.storage._bucket_ensured', False)
    @patch.dict('os.environ', {'SUPABASE_URL': 'https://test-project.supabase.co', 'SUPABASE_SERVICE_ROLE_KEY': 'test-key'})
    @patch('core.storage._session.post')
    def test_accept_sets_signed_at_ip_and_signature(self, mock_post):
        mock_post.side_effect = [
            Mock(status_code=200, text='{}'),  # bucket ensure
            Mock(status_code=200, text='{}'),  # object upload
        ]
        anon = APIClient()
        response = anon.post(
            f'/api/v1/public/quotes/track/{self.quote.tracking_token}/accept/',
            {'signature': _signature_data_url()},
            format='json',
            REMOTE_ADDR='203.0.113.5',
        )
        self.assertEqual(response.status_code, 200)
        self.assertEqual(response.json()['status'], 'ACCEPTE')
        self.assertTrue(response.json()['signature_url'])
        self.quote.refresh_from_db()
        self.assertIsNotNone(self.quote.signed_at)
        self.assertEqual(self.quote.accepted_ip, '203.0.113.5')
        self.assertTrue(self.quote.signature_url)

    def test_accept_without_signature_is_rejected(self):
        anon = APIClient()
        response = anon.post(f'/api/v1/public/quotes/track/{self.quote.tracking_token}/accept/')
        self.assertEqual(response.status_code, 400)
        self.quote.refresh_from_db()
        self.assertEqual(self.quote.status, Quote.Status.ENVOYE)

    def test_cannot_accept_a_draft_quote(self):
        self.quote.status = Quote.Status.BROUILLON
        self.quote.save(update_fields=['status'])
        anon = APIClient()
        response = anon.post(
            f'/api/v1/public/quotes/track/{self.quote.tracking_token}/accept/',
            {'signature': _signature_data_url()}, format='json',
        )
        self.assertEqual(response.status_code, 400)

    @patch('core.storage._bucket_ensured', False)
    @patch.dict('os.environ', {'SUPABASE_URL': 'https://test-project.supabase.co', 'SUPABASE_SERVICE_ROLE_KEY': 'test-key'})
    @patch('core.storage._session.post')
    def test_accepting_twice_is_idempotent(self, mock_post):
        mock_post.side_effect = [
            Mock(status_code=200, text='{}'),
            Mock(status_code=200, text='{}'),
        ]
        anon = APIClient()
        anon.post(
            f'/api/v1/public/quotes/track/{self.quote.tracking_token}/accept/',
            {'signature': _signature_data_url()}, format='json',
        )
        # Already ACCEPTE — the view returns early before re-validating the
        # signature, so a second call (even without one) must still succeed.
        response = anon.post(f'/api/v1/public/quotes/track/{self.quote.tracking_token}/accept/')
        self.assertEqual(response.status_code, 200)
        self.assertEqual(response.json()['status'], 'ACCEPTE')

    @patch('core.storage._bucket_ensured', False)
    @patch.dict('os.environ', {'SUPABASE_URL': 'https://test-project.supabase.co', 'SUPABASE_SERVICE_ROLE_KEY': 'test-key'})
    @patch('core.storage._session.post')
    @patch('marketing.views.notify_roles')
    def test_accepting_creates_a_project_for_technique(self, mock_notify_roles, mock_post):
        # Decision du 13/09/2026 : un devis accepte fait apparaitre le
        # projet dans le gestionnaire de l'equipe technique.
        from projects.models import Project

        mock_post.side_effect = [
            Mock(status_code=200, text='{}'),
            Mock(status_code=200, text='{}'),
        ]
        self.quote.total_ttc = Decimal('1500000.00')
        self.quote.save(update_fields=['total_ttc'])
        anon = APIClient()
        response = anon.post(
            f'/api/v1/public/quotes/track/{self.quote.tracking_token}/accept/',
            {'signature': _signature_data_url()}, format='json',
        )
        self.assertEqual(response.status_code, 200)

        self.quote.refresh_from_db()
        self.assertIsNotNone(self.quote.project_id)
        project = Project.objects.get(pk=self.quote.project_id)
        self.assertIn('Client X', project.name)
        self.assertIn(self.quote.quote_number, project.name)
        self.assertEqual(project.budget, Decimal('1500000.00'))
        mock_notify_roles.assert_called_once()

    @patch('core.storage._bucket_ensured', False)
    @patch.dict('os.environ', {'SUPABASE_URL': 'https://test-project.supabase.co', 'SUPABASE_SERVICE_ROLE_KEY': 'test-key'})
    @patch('core.storage._session.post')
    def test_accepting_twice_does_not_create_a_second_project(self, mock_post):
        from projects.models import Project

        mock_post.side_effect = [
            Mock(status_code=200, text='{}'),
            Mock(status_code=200, text='{}'),
        ]
        anon = APIClient()
        anon.post(
            f'/api/v1/public/quotes/track/{self.quote.tracking_token}/accept/',
            {'signature': _signature_data_url()}, format='json',
        )
        anon.post(f'/api/v1/public/quotes/track/{self.quote.tracking_token}/accept/')

        self.assertEqual(Project.objects.count(), 1)


class QuoteSettingsViewTests(APITestCase):
    def setUp(self):
        self.commercial = User.objects.create(email='devis-commercial@sokensdigital.com', first_name='Commercial')
        _give_role(self.commercial, ROLE_COMMERCIAL)
        self.chef_projet = User.objects.create(email='devis-chef@sokensdigital.com', first_name='Chef')
        _give_role(self.chef_projet, ROLE_PROJECT_MANAGER)
        self.outsider = User.objects.create(email='devis-dev@sokensdigital.com', first_name='Dev')
        _give_role(self.outsider, ROLE_DEVELOPER)

        self.client_commercial = APIClient()
        self.client_commercial.force_authenticate(user=self.commercial)
        self.client_chef = APIClient()
        self.client_chef.force_authenticate(user=self.chef_projet)
        self.client_outsider = APIClient()
        self.client_outsider.force_authenticate(user=self.outsider)

    def test_commercial_can_read_and_update_settings(self):
        get_response = self.client_commercial.get('/api/v1/marketing/quote-settings/')
        self.assertEqual(get_response.status_code, 200)
        self.assertIn('default_payment_terms', get_response.json())

        patch_response = self.client_commercial.patch(
            '/api/v1/marketing/quote-settings/',
            {'footer_note': 'Nouvelle note.'},
            format='json',
        )
        self.assertEqual(patch_response.status_code, 200)
        self.assertEqual(patch_response.json()['footer_note'], 'Nouvelle note.')

    def test_settings_are_a_singleton(self):
        first = self.client_commercial.get('/api/v1/marketing/quote-settings/').json()
        second = self.client_commercial.get('/api/v1/marketing/quote-settings/').json()
        self.assertEqual(first, second)
        from marketing.models import QuoteSettings
        self.assertEqual(QuoteSettings.objects.count(), 1)

    def test_chef_de_projet_can_read_but_not_update(self):
        self.assertEqual(self.client_chef.get('/api/v1/marketing/quote-settings/').status_code, 200)
        response = self.client_chef.patch('/api/v1/marketing/quote-settings/', {'footer_note': 'x'}, format='json')
        self.assertEqual(response.status_code, 403)

    def test_outsider_forbidden(self):
        self.assertEqual(self.client_outsider.get('/api/v1/marketing/quote-settings/').status_code, 403)


class PageSectionViewSetTests(APITestCase):
    def setUp(self):
        self.marketing_user = User.objects.create(email='marketing2@sokensdigital.com', first_name='Marketing')
        _give_role(self.marketing_user, ROLE_RESPONSABLE_MARKETING_COM)

        self.outsider = User.objects.create(email='dev4@sokensdigital.com', first_name='Dev')
        _give_role(self.outsider, ROLE_DEVELOPER)

        self.client_marketing = APIClient()
        self.client_marketing.force_authenticate(user=self.marketing_user)

        self.client_outsider = APIClient()
        self.client_outsider.force_authenticate(user=self.outsider)

        # The data migration (0006_seed_page_sections) already seeds one row
        # per (page, section_key) — update it rather than creating a
        # duplicate, since that pair is unique-constrained.
        self.hero = PageSection.objects.get(page='ACCUEIL', section_key='hero')
        self.hero.title = 'Titre initial'
        self.hero.items = [{'value': '150+', 'label': 'Projets livrés'}]
        self.hero.save(update_fields=['title', 'items'])

    def test_marketing_can_list_sections_for_a_page(self):
        response = self.client_marketing.get('/api/v1/marketing/cms/page-sections/?page=ACCUEIL')
        self.assertEqual(response.status_code, 200)
        # 8 sections seeded by the data migration (0006_seed_page_sections),
        # unpaginated (see PageSectionViewSet docstring).
        self.assertEqual(len(response.json()), 8)

    def test_expertise_and_tracking_pages_seeded(self):
        # 5 sections seeded by 0008_seed_expertise_and_tracking_sections,
        # + expertise_cta added by 0039_seed_vitrine_v2_content.
        response = self.client_marketing.get('/api/v1/marketing/cms/page-sections/?page=EXPERTISE')
        self.assertEqual(len(response.json()), 6)
        # 2 sections.
        response = self.client_marketing.get('/api/v1/marketing/cms/page-sections/?page=SUIVI_PROJET')
        self.assertEqual(len(response.json()), 2)

    def test_vitrine_v2_pages_seeded(self):
        # Projets, Blog et Contact : 2 sections chacune (0039_seed_vitrine_v2_content).
        for page, keys in {
            'PROJETS': {'projects_hero', 'projects_cta'},
            'BLOG': {'blog_hero', 'blog_cta'},
            'CONTACT': {'contact_hero', 'contact_form'},
        }.items():
            response = self.client_marketing.get(f'/api/v1/marketing/cms/page-sections/?page={page}')
            self.assertEqual({row['section_key'] for row in response.json()}, keys)

    def test_vitrine_v2_content_keeps_real_data(self):
        # Textes du nouveau design (setUp réécrit le titre du hero, d'où le CTA ici).
        cta = PageSection.objects.get(page='ACCUEIL', section_key='cta')
        self.assertEqual(cta.title, 'Un projet en tête ? *Parlons-en.*')
        self.assertEqual(cta.cta_link, '/contact')
        hero = PageSection.objects.get(page='ACCUEIL', section_key='hero')
        self.assertIn('site web', hero.extra['rotating_words'])
        team = PageSection.objects.get(page='ACCUEIL', section_key='team')
        self.assertEqual(team.items[0]['name'], 'Jackie MOUBEYI')
        self.assertIn('photo_url', team.items[0])
        form = PageSection.objects.get(page='CONTACT', section_key='contact_form')
        self.assertEqual(form.items[-1]['label'], 'Autre')

    def test_public_endpoint_exposes_extra(self):
        body = APIClient().get('/api/v1/public/cms/page-sections/?page=CONTACT').json()
        hero = next(row for row in body if row['section_key'] == 'contact_hero')
        self.assertEqual(hero['extra']['team_title'], 'Une équipe à Libreville vous répond')

    def test_outsider_forbidden(self):
        response = self.client_outsider.get('/api/v1/marketing/cms/page-sections/?page=ACCUEIL')
        self.assertEqual(response.status_code, 403)

    def test_marketing_can_edit_section_content(self):
        response = self.client_marketing.patch(
            f'/api/v1/marketing/cms/page-sections/{self.hero.id}/',
            {'title': 'Nouveau titre', 'items': [{'value': '200+', 'label': 'Projets livrés'}]},
            format='json',
        )
        self.assertEqual(response.status_code, 200)
        self.hero.refresh_from_db()
        self.assertEqual(self.hero.title, 'Nouveau titre')
        self.assertEqual(self.hero.items[0]['value'], '200+')

    def test_page_and_section_key_are_read_only(self):
        response = self.client_marketing.patch(
            f'/api/v1/marketing/cms/page-sections/{self.hero.id}/',
            {'page': 'EXPERTISE', 'section_key': 'cta'},
            format='json',
        )
        self.assertEqual(response.status_code, 200)
        self.hero.refresh_from_db()
        self.assertEqual(self.hero.page, 'ACCUEIL')
        self.assertEqual(self.hero.section_key, 'hero')

    def test_put_not_allowed(self):
        response = self.client_marketing.put(
            f'/api/v1/marketing/cms/page-sections/{self.hero.id}/', {'title': 'X'}, format='json',
        )
        self.assertEqual(response.status_code, 405)

    def test_public_endpoint_returns_only_active_sections_for_requested_page(self):
        PageSection.objects.filter(page='ACCUEIL', section_key='cta').update(is_active=False)
        anon = APIClient()
        response = anon.get('/api/v1/public/cms/page-sections/?page=ACCUEIL')
        self.assertEqual(response.status_code, 200)
        keys = [row['section_key'] for row in response.json()]
        self.assertIn('hero', keys)
        self.assertNotIn('cta', keys)

    def test_public_endpoint_requires_page_param(self):
        anon = APIClient()
        response = anon.get('/api/v1/public/cms/page-sections/')
        self.assertEqual(response.json(), [])

    def test_public_endpoint_hides_id_and_is_active(self):
        anon = APIClient()
        body = anon.get('/api/v1/public/cms/page-sections/?page=ACCUEIL').json()
        self.assertNotIn('id', body[0])
        self.assertNotIn('is_active', body[0])


class ImageUploadViewTests(APITestCase):
    def setUp(self):
        self.marketing_user = User.objects.create(email='uploadmkt@sokensdigital.com', first_name='Marketing')
        _give_role(self.marketing_user, ROLE_RESPONSABLE_MARKETING_COM)
        self.outsider = User.objects.create(email='uploaddev@sokensdigital.com', first_name='Dev')
        _give_role(self.outsider, ROLE_DEVELOPER)

        self.client_marketing = APIClient()
        self.client_marketing.force_authenticate(user=self.marketing_user)
        self.client_outsider = APIClient()
        self.client_outsider.force_authenticate(user=self.outsider)

    def image_file(self, content_type='image/png', name='logo.png', size=None):
        # `size` (oversized-rejection test): garbage bytes are fine — the
        # size check runs before anything tries to decode them as an image.
        if size is not None:
            content = b'\x00' * size
        else:
            buffer = io.BytesIO()
            Image.new('RGB', (10, 10), color='red').save(buffer, format='PNG')
            content = buffer.getvalue()
        return SimpleUploadedFile(name, content, content_type=content_type)

    @patch('core.storage._bucket_ensured', False)
    @patch.dict('os.environ', {'SUPABASE_URL': 'https://test-project.supabase.co', 'SUPABASE_SERVICE_ROLE_KEY': 'test-key'})
    @patch('core.storage._session.post')
    def test_marketing_can_upload_image(self, mock_post):
        mock_post.side_effect = [
            Mock(status_code=200, text='{}'),  # bucket ensure
            Mock(status_code=200, text='{}'),  # object upload
        ]
        response = self.client_marketing.post(
            '/api/v1/marketing/cms/upload-image/', {'file': self.image_file()}, format='multipart',
        )
        self.assertEqual(response.status_code, 201)
        self.assertTrue(response.json()['url'].startswith('https://test-project.supabase.co/storage/v1/object/public/site-content/page-sections/'))

    def test_outsider_forbidden(self):
        response = self.client_outsider.post(
            '/api/v1/marketing/cms/upload-image/', {'file': self.image_file()}, format='multipart',
        )
        self.assertEqual(response.status_code, 403)

    def test_no_file_rejected(self):
        response = self.client_marketing.post('/api/v1/marketing/cms/upload-image/', {}, format='multipart')
        self.assertEqual(response.status_code, 400)

    def test_wrong_content_type_rejected(self):
        response = self.client_marketing.post(
            '/api/v1/marketing/cms/upload-image/',
            {'file': self.image_file(content_type='application/pdf', name='doc.pdf')},
            format='multipart',
        )
        self.assertEqual(response.status_code, 400)

    def test_oversized_file_rejected(self):
        response = self.client_marketing.post(
            '/api/v1/marketing/cms/upload-image/',
            {'file': self.image_file(size=6 * 1024 * 1024)},
            format='multipart',
        )
        self.assertEqual(response.status_code, 400)

    @patch('core.storage._bucket_ensured', False)
    @patch.dict('os.environ', {'SUPABASE_URL': 'https://test-project.supabase.co', 'SUPABASE_SERVICE_ROLE_KEY': 'test-key'})
    @patch('core.storage._session.post')
    def test_supabase_failure_returns_502(self, mock_post):
        mock_post.side_effect = [
            Mock(status_code=200, text='{}'),
            Mock(status_code=500, text='internal error'),
        ]
        response = self.client_marketing.post(
            '/api/v1/marketing/cms/upload-image/', {'file': self.image_file()}, format='multipart',
        )
        self.assertEqual(response.status_code, 502)


class VideoUploadViewTests(APITestCase):
    def setUp(self):
        self.marketing_user = User.objects.create(email='uploadvidmkt@sokensdigital.com', first_name='Marketing')
        _give_role(self.marketing_user, ROLE_RESPONSABLE_MARKETING_COM)
        self.outsider = User.objects.create(email='uploadviddev@sokensdigital.com', first_name='Dev')
        _give_role(self.outsider, ROLE_DEVELOPER)

        self.client_marketing = APIClient()
        self.client_marketing.force_authenticate(user=self.marketing_user)
        self.client_outsider = APIClient()
        self.client_outsider.force_authenticate(user=self.outsider)

    def video_file(self, content_type='video/mp4', name='demo.mp4', size=100):
        return SimpleUploadedFile(name, b'\x00' * size, content_type=content_type)

    @patch('core.storage._bucket_ensured', False)
    @patch.dict('os.environ', {'SUPABASE_URL': 'https://test-project.supabase.co', 'SUPABASE_SERVICE_ROLE_KEY': 'test-key'})
    @patch('core.storage._session.post')
    def test_marketing_can_upload_video(self, mock_post):
        mock_post.side_effect = [
            Mock(status_code=200, text='{}'),
            Mock(status_code=200, text='{}'),
        ]
        response = self.client_marketing.post(
            '/api/v1/marketing/cms/upload-video/', {'file': self.video_file()}, format='multipart',
        )
        self.assertEqual(response.status_code, 201)
        self.assertTrue(response.json()['url'].startswith('https://test-project.supabase.co/storage/v1/object/public/site-content/showcase-projects/'))

    def test_outsider_forbidden(self):
        response = self.client_outsider.post(
            '/api/v1/marketing/cms/upload-video/', {'file': self.video_file()}, format='multipart',
        )
        self.assertEqual(response.status_code, 403)

    def test_image_content_type_rejected(self):
        response = self.client_marketing.post(
            '/api/v1/marketing/cms/upload-video/',
            {'file': self.video_file(content_type='image/png', name='logo.png')},
            format='multipart',
        )
        self.assertEqual(response.status_code, 400)

    def test_oversized_file_rejected(self):
        response = self.client_marketing.post(
            '/api/v1/marketing/cms/upload-video/',
            {'file': self.video_file(size=26 * 1024 * 1024)},
            format='multipart',
        )
        self.assertEqual(response.status_code, 400)


class SiteSettingsViewTests(APITestCase):
    def setUp(self):
        self.marketing_user = User.objects.create(email='chrome-mkt@sokensdigital.com', first_name='Marketing')
        _give_role(self.marketing_user, ROLE_RESPONSABLE_MARKETING_COM)
        self.outsider = User.objects.create(email='chrome-dev@sokensdigital.com', first_name='Dev')
        _give_role(self.outsider, ROLE_DEVELOPER)

        self.client_marketing = APIClient()
        self.client_marketing.force_authenticate(user=self.marketing_user)
        self.client_outsider = APIClient()
        self.client_outsider.force_authenticate(user=self.outsider)

    def test_public_can_read_settings(self):
        anon = APIClient()
        response = anon.get('/api/v1/public/site-settings/')
        self.assertEqual(response.status_code, 200)
        self.assertIn('services_links', response.json())

    def test_settings_are_a_singleton(self):
        anon = APIClient()
        first = anon.get('/api/v1/public/site-settings/').json()
        second = anon.get('/api/v1/public/site-settings/').json()
        self.assertEqual(first, second)
        from marketing.models import SiteSettings
        self.assertEqual(SiteSettings.objects.count(), 1)

    def test_marketing_can_update_settings(self):
        response = self.client_marketing.patch(
            '/api/v1/marketing/cms/site-settings/',
            {'tagline': 'Nouvelle signature.', 'services_links': [{'label': 'Audit'}]},
            format='json',
        )
        self.assertEqual(response.status_code, 200)
        self.assertEqual(response.json()['tagline'], 'Nouvelle signature.')

        anon = APIClient()
        public = anon.get('/api/v1/public/site-settings/').json()
        self.assertEqual(public['tagline'], 'Nouvelle signature.')
        self.assertEqual(public['services_links'], [{'label': 'Audit'}])

    def test_marketing_can_update_legal_texts(self):
        # Decision du 13/09/2026 : CGU/CGV/mentions legales/politique de
        # confidentialite editables ici, consultables cote public.
        response = self.client_marketing.patch(
            '/api/v1/marketing/cms/site-settings/',
            {
                'cgu_text': 'Texte des CGU.',
                'cgv_text': 'Texte des CGV.',
                'mentions_legales_text': 'Texte des mentions legales.',
                'politique_confidentialite_text': 'Texte de la politique de confidentialite.',
            },
            format='json',
        )
        self.assertEqual(response.status_code, 200)
        self.assertEqual(response.json()['cgu_text'], 'Texte des CGU.')

        anon = APIClient()
        public = anon.get('/api/v1/public/site-settings/').json()
        self.assertEqual(public['cgv_text'], 'Texte des CGV.')
        self.assertEqual(public['mentions_legales_text'], 'Texte des mentions legales.')
        self.assertEqual(public['politique_confidentialite_text'], 'Texte de la politique de confidentialite.')

    def test_outsider_cannot_update_settings(self):
        response = self.client_outsider.patch(
            '/api/v1/marketing/cms/site-settings/', {'tagline': 'Hack'}, format='json',
        )
        self.assertEqual(response.status_code, 403)

    def test_anonymous_cannot_update_settings(self):
        anon = APIClient()
        response = anon.patch('/api/v1/marketing/cms/site-settings/', {'tagline': 'Hack'}, format='json')
        self.assertIn(response.status_code, (401, 403))

    def test_legal_texts_are_sanitized_html(self):
        # Passés en rich text (éditeur Tiptap) depuis le 27/09/2026 — un
        # <script> injecté doit être retiré au stockage, pas seulement à
        # l'affichage (défense contre XSS stocké, cf. core.sanitize).
        response = self.client_marketing.patch(
            '/api/v1/marketing/cms/site-settings/',
            {'cgu_text': '<p>Bonjour</p><script>alert(1)</script>'},
            format='json',
        )
        self.assertEqual(response.status_code, 200)
        self.assertEqual(response.json()['cgu_text'], '<p>Bonjour</p>')


def _mock_response(status_code=200, json_data=None):
    response = Mock()
    response.status_code = status_code
    response.json.return_value = json_data or {}
    response.text = str(json_data)
    return response


class FacebookPublishingTests(TestCase):
    """marketing/publishing.py — no real Graph API calls happen here:
    requests.post is mocked throughout. Credentials come from
    SocialMediaCredentials (configured via Paramètres), not settings —
    blank by default, so the "not configured" path is exactly what runs
    today, in production, until a Super-Admin fills in the form."""

    def test_raises_not_configured_when_credentials_are_blank(self):
        from marketing.publishing import PublishingNotConfiguredError, publish_to_facebook

        post = SocialPost(title='x', content='hello', platform=SocialPost.Platform.FACEBOOK)
        with self.assertRaises(PublishingNotConfiguredError):
            publish_to_facebook(post)

    def test_text_only_post_uses_feed_endpoint(self):
        from marketing.models import SocialMediaCredentials
        from marketing.publishing import publish_to_facebook

        SocialMediaCredentials.objects.create(facebook_page_id='999', facebook_access_token='tok')
        post = SocialPost(title='x', content='Bonjour Facebook', platform=SocialPost.Platform.FACEBOOK)
        with patch('marketing.publishing.requests.post') as mock_post:
            mock_post.return_value = _mock_response(200, {'id': '999_111'})
            url = publish_to_facebook(post)

        called_url = mock_post.call_args.args[0]
        self.assertTrue(called_url.endswith('/999/feed'))
        self.assertEqual(mock_post.call_args.kwargs['data']['message'], 'Bonjour Facebook')
        self.assertEqual(url, 'https://www.facebook.com/999_111')

    def test_post_with_image_uses_photos_endpoint(self):
        from marketing.models import SocialMediaCredentials
        from marketing.publishing import publish_to_facebook

        SocialMediaCredentials.objects.create(facebook_page_id='999', facebook_access_token='tok')
        post = SocialPost(
            title='x', content='Regardez', platform=SocialPost.Platform.FACEBOOK,
            image_path='https://example.com/pic.jpg',
        )
        with patch('marketing.publishing.requests.post') as mock_post:
            mock_post.return_value = _mock_response(200, {'id': 'photo1', 'post_id': '999_222'})
            url = publish_to_facebook(post)

        called_url = mock_post.call_args.args[0]
        self.assertTrue(called_url.endswith('/999/photos'))
        self.assertEqual(mock_post.call_args.kwargs['data']['url'], 'https://example.com/pic.jpg')
        self.assertEqual(url, 'https://www.facebook.com/999_222')

    def test_api_error_raises_publishing_error(self):
        from marketing.models import SocialMediaCredentials
        from marketing.publishing import PublishingError, publish_to_facebook

        SocialMediaCredentials.objects.create(facebook_page_id='999', facebook_access_token='tok')
        post = SocialPost(title='x', content='hello', platform=SocialPost.Platform.FACEBOOK)
        with patch('marketing.publishing.requests.post') as mock_post:
            mock_post.return_value = _mock_response(400, {'error': {'message': 'Invalid token'}})
            with self.assertRaises(PublishingError):
                publish_to_facebook(post)


class InstagramPublishingTests(TestCase):
    """A single image posts directly; more than one posts as a real
    carousel (child containers, then a parent CAROUSEL container) — see
    marketing/publishing.py::publish_to_instagram."""

    def _credentials(self):
        from marketing.models import SocialMediaCredentials
        return SocialMediaCredentials.objects.create(
            instagram_business_account_id='ig123', facebook_access_token='tok',
        )

    def test_raises_not_configured_when_credentials_are_blank(self):
        from marketing.publishing import PublishingNotConfiguredError, publish_to_instagram

        post = SocialPost(title='x', content='hello', platform=SocialPost.Platform.INSTAGRAM, image_path='https://example.com/a.jpg')
        with self.assertRaises(PublishingNotConfiguredError):
            publish_to_instagram(post)

    def test_single_image_posts_directly(self):
        from marketing.publishing import publish_to_instagram

        self._credentials()
        post = SocialPost(
            title='x', content='Regardez', platform=SocialPost.Platform.INSTAGRAM,
            image_path='https://example.com/a.jpg',
        )
        with patch('marketing.publishing.requests.post') as mock_post, \
                patch('marketing.publishing.requests.get') as mock_get:
            mock_post.side_effect = [
                _mock_response(200, {'id': 'container1'}),
                _mock_response(200, {'id': 'media1'}),
            ]
            mock_get.return_value = _mock_response(200, {'permalink': 'https://www.instagram.com/p/abc/'})
            url = publish_to_instagram(post)

        self.assertEqual(mock_post.call_count, 2)
        first_call_kwargs = mock_post.call_args_list[0].kwargs
        self.assertEqual(first_call_kwargs['data']['image_url'], 'https://example.com/a.jpg')
        self.assertNotIn('is_carousel_item', first_call_kwargs['data'])
        self.assertEqual(url, 'https://www.instagram.com/p/abc/')

    def test_multiple_images_post_as_carousel(self):
        from marketing.publishing import publish_to_instagram

        self._credentials()
        post = SocialPost(
            title='x', content='Regardez', platform=SocialPost.Platform.INSTAGRAM,
            image_path='https://example.com/a.jpg', additional_images=['https://example.com/b.jpg'],
        )
        with patch('marketing.publishing.requests.post') as mock_post, \
                patch('marketing.publishing.requests.get') as mock_get:
            mock_post.side_effect = [
                _mock_response(200, {'id': 'child1'}),
                _mock_response(200, {'id': 'child2'}),
                _mock_response(200, {'id': 'carousel1'}),
                _mock_response(200, {'id': 'media1'}),
            ]
            mock_get.return_value = _mock_response(200, {'permalink': 'https://www.instagram.com/p/xyz/'})
            url = publish_to_instagram(post)

        self.assertEqual(mock_post.call_count, 4)
        carousel_call_kwargs = mock_post.call_args_list[2].kwargs
        self.assertEqual(carousel_call_kwargs['data']['media_type'], 'CAROUSEL')
        self.assertEqual(carousel_call_kwargs['data']['children'], 'child1,child2')
        self.assertEqual(url, 'https://www.instagram.com/p/xyz/')

    def test_requires_at_least_one_image(self):
        from marketing.publishing import PublishingError, publish_to_instagram

        self._credentials()
        post = SocialPost(title='x', content='hello', platform=SocialPost.Platform.INSTAGRAM)
        with self.assertRaises(PublishingError):
            publish_to_instagram(post)


class RunScheduledPublishingTests(TestCase):
    def setUp(self):
        self.past = timezone.now() - timezone.timedelta(hours=1)
        self.future = timezone.now() + timezone.timedelta(hours=1)

    def _facebook_credentials(self):
        from marketing.models import SocialMediaCredentials
        return SocialMediaCredentials.objects.create(facebook_page_id='999', facebook_access_token='tok')

    def test_skips_everything_when_not_configured(self):
        from marketing.publishing import run_scheduled_publishing

        post = SocialPost.objects.create(
            title='x', content='hello', platform=SocialPost.Platform.FACEBOOK,
            status=SocialPost.Status.PROGRAMME, scheduled_at=self.past,
        )
        results = run_scheduled_publishing()
        self.assertEqual(results, [])
        post.refresh_from_db()
        self.assertEqual(post.status, SocialPost.Status.PROGRAMME)

    def test_publishes_due_facebook_posts(self):
        from marketing.publishing import run_scheduled_publishing

        self._facebook_credentials()
        post = SocialPost.objects.create(
            title='x', content='hello', platform=SocialPost.Platform.FACEBOOK,
            status=SocialPost.Status.PROGRAMME, scheduled_at=self.past,
        )
        with patch('marketing.publishing.requests.post') as mock_post:
            mock_post.return_value = _mock_response(200, {'id': '999_333'})
            results = run_scheduled_publishing()

        self.assertEqual(len(results), 1)
        post.refresh_from_db()
        self.assertEqual(post.status, SocialPost.Status.PUBLIE)
        self.assertEqual(post.post_url, 'https://www.facebook.com/999_333')
        self.assertIsNotNone(post.published_at)

    def test_marks_failed_on_api_error_with_note(self):
        from marketing.publishing import run_scheduled_publishing

        self._facebook_credentials()
        post = SocialPost.objects.create(
            title='x', content='hello', platform=SocialPost.Platform.FACEBOOK,
            status=SocialPost.Status.PROGRAMME, scheduled_at=self.past,
        )
        with patch('marketing.publishing.requests.post') as mock_post:
            mock_post.return_value = _mock_response(400, {'error': {'message': 'Invalid token'}})
            run_scheduled_publishing()

        post.refresh_from_db()
        self.assertEqual(post.status, SocialPost.Status.ECHEC)
        self.assertIn('Invalid token', post.notes)

    def test_ignores_posts_not_due_yet(self):
        from marketing.publishing import run_scheduled_publishing

        self._facebook_credentials()
        post = SocialPost.objects.create(
            title='x', content='hello', platform=SocialPost.Platform.FACEBOOK,
            status=SocialPost.Status.PROGRAMME, scheduled_at=self.future,
        )
        with patch('marketing.publishing.requests.post') as mock_post:
            run_scheduled_publishing()
        mock_post.assert_not_called()
        post.refresh_from_db()
        self.assertEqual(post.status, SocialPost.Status.PROGRAMME)


class PublishScheduledPostsCommandTests(TestCase):
    def test_command_runs_and_reports_when_nothing_is_due(self):
        from django.core.management import call_command

        out = io.StringIO()
        call_command('publish_scheduled_posts', stdout=out)
        self.assertIn('Aucune publication', out.getvalue())


class SocialMediaCredentialsViewTests(APITestCase):
    def setUp(self):
        self.super_admin = User.objects.create(email='admin@sokensdigital.com', first_name='Admin')
        _give_role(self.super_admin, ROLE_SUPER_ADMIN)

        self.marketing_user = User.objects.create(email='marketing2@sokensdigital.com', first_name='Marketing')
        _give_role(self.marketing_user, ROLE_RESPONSABLE_MARKETING_COM)

        self.client_admin = APIClient()
        self.client_admin.force_authenticate(user=self.super_admin)

        self.client_marketing = APIClient()
        self.client_marketing.force_authenticate(user=self.marketing_user)

    def test_super_admin_can_read_and_write(self):
        response = self.client_admin.patch(
            '/api/v1/marketing/social-media-credentials/',
            {'facebook_page_id': '123', 'facebook_access_token': 'secret-token'},
            format='json',
        )
        self.assertEqual(response.status_code, 200)
        self.assertTrue(response.json()['facebook_configured'])
        self.assertNotIn('facebook_access_token', response.json())

    def test_responsable_marketing_forbidden(self):
        response = self.client_marketing.get('/api/v1/marketing/social-media-credentials/')
        self.assertEqual(response.status_code, 403)

    def test_unauthenticated_forbidden(self):
        response = APIClient().get('/api/v1/marketing/social-media-credentials/')
        self.assertIn(response.status_code, (401, 403))


class SpecificationViewSetTests(APITestCase):
    def setUp(self):
        self.marketing_user = User.objects.create(email='marketing-spec@sokensdigital.com', first_name='Marketing')
        _give_role(self.marketing_user, ROLE_RESPONSABLE_MARKETING_COM)

        self.chef_projet = User.objects.create(email='chef-spec@sokensdigital.com', first_name='Chef')
        _give_role(self.chef_projet, ROLE_PROJECT_MANAGER)

        self.developer = User.objects.create(email='dev-spec@sokensdigital.com', first_name='Dev')
        _give_role(self.developer, ROLE_DEVELOPER)

        self.outsider = User.objects.create(email='outsider-spec@sokensdigital.com', first_name='Outsider')
        _give_role(self.outsider, ROLE_COMMERCIAL)

        self.client_marketing = APIClient()
        self.client_marketing.force_authenticate(user=self.marketing_user)
        self.client_chef = APIClient()
        self.client_chef.force_authenticate(user=self.chef_projet)
        self.client_dev = APIClient()
        self.client_dev.force_authenticate(user=self.developer)
        self.client_outsider = APIClient()
        self.client_outsider.force_authenticate(user=self.outsider)

    def payload(self, **overrides):
        data = {
            'spec_type': 'FONCTIONNEL',
            'title': 'Espace client',
            'lines': [
                {'interface_name': "Page d'accueil", 'objective': "Présenter l'offre en un coup d'œil."},
            ],
        }
        data.update(overrides)
        return data

    def test_marketing_can_create_functional_spec(self):
        response = self.client_marketing.post('/api/v1/marketing/specifications/', self.payload(), format='json')
        self.assertEqual(response.status_code, 201)
        body = response.json()
        self.assertTrue(body['spec_number'].startswith('CDF-'))
        self.assertEqual(body['status'], 'BROUILLON')
        self.assertEqual(len(body['lines']), 1)

    def test_technical_spec_gets_different_prefix(self):
        response = self.client_dev.post(
            '/api/v1/marketing/specifications/', self.payload(spec_type='TECHNIQUE'), format='json',
        )
        self.assertEqual(response.status_code, 201)
        self.assertTrue(response.json()['spec_number'].startswith('CDT-'))

    def test_chef_de_projet_can_create_and_edit(self):
        create_response = self.client_chef.post('/api/v1/marketing/specifications/', self.payload(), format='json')
        self.assertEqual(create_response.status_code, 201)
        spec_id = create_response.json()['id']
        edit_response = self.client_chef.patch(
            f'/api/v1/marketing/specifications/{spec_id}/', {'title': 'Espace client v2'}, format='json',
        )
        self.assertEqual(edit_response.status_code, 200)
        self.assertEqual(edit_response.json()['title'], 'Espace client v2')

    def test_any_editor_can_edit_anothers_spec(self):
        """Collaborative document — no per-owner restriction, unlike Quote."""
        create_response = self.client_marketing.post('/api/v1/marketing/specifications/', self.payload(), format='json')
        spec_id = create_response.json()['id']
        response = self.client_dev.patch(
            f'/api/v1/marketing/specifications/{spec_id}/', {'status': 'FINALISE'}, format='json',
        )
        self.assertEqual(response.status_code, 200)
        self.assertEqual(response.json()['status'], 'FINALISE')

    def test_outsider_forbidden(self):
        response = self.client_outsider.post('/api/v1/marketing/specifications/', self.payload(), format='json')
        self.assertEqual(response.status_code, 403)

    def test_unauthenticated_forbidden(self):
        response = APIClient().get('/api/v1/marketing/specifications/')
        self.assertIn(response.status_code, (401, 403))

    def test_list_uses_lightweight_serializer(self):
        Specification.objects.create(spec_type='FONCTIONNEL', title='Test', created_by=self.marketing_user)
        response = self.client_marketing.get('/api/v1/marketing/specifications/')
        self.assertEqual(response.status_code, 200)
        self.assertNotIn('lines', response.json()['results'][0])


class BlogModerationFilterTests(TestCase):
    """marketing.moderation.screen_comment — pas de dépendance Firestore."""

    def test_flags_insult(self):
        from marketing.moderation import screen_comment
        self.assertTrue(screen_comment("Espèce de connard, ton article est nul."))

    def test_flags_raw_link_as_spam(self):
        from marketing.moderation import screen_comment
        self.assertTrue(screen_comment("Visitez https://spam.example pour gagner de l'argent"))

    def test_lets_normal_comment_through(self):
        from marketing.moderation import screen_comment
        self.assertFalse(screen_comment("Super article, merci pour ces explications claires !"))


class PublicBlogCommentTests(APITestCase):
    """Firestore est mocké au niveau des fonctions importées dans
    marketing.views — même approche que ProvisionUserViewTests
    (core/tests.py) pour create_profile."""

    def setUp(self):
        cache.clear()
        self.client = APIClient()

    @patch('marketing.views.create_blog_comment')
    def test_public_can_post_comment(self, mock_create):
        mock_create.return_value = {
            'id': 'abc123', 'slug': 'mon-article', 'pseudo': 'Visiteur42',
            'text': 'Super article !', 'status': 'VISIBLE', 'flagReason': None,
            'reportCount': 0, 'createdAt': None, 'moderatedAt': None, 'moderatedBy': None,
        }
        response = self.client.post(
            '/api/v1/public/cms/blog/mon-article/comments/',
            {'pseudo': 'Visiteur42', 'text': 'Super article !'},
            format='json',
        )
        self.assertEqual(response.status_code, 201)
        self.assertEqual(response.json()['pseudo'], 'Visiteur42')
        mock_create.assert_called_once_with('mon-article', 'Visiteur42', 'Super article !', 'VISIBLE', None)

    @patch('marketing.views.create_blog_comment')
    def test_offensive_comment_is_queued_not_published(self, mock_create):
        mock_create.return_value = {'id': 'x', 'createdAt': None}
        response = self.client.post(
            '/api/v1/public/cms/blog/mon-article/comments/',
            {'pseudo': 'Anonyme', 'text': 'Espèce de connard'},
            format='json',
        )
        self.assertEqual(response.status_code, 202)
        self.assertTrue(response.json()['pending'])
        mock_create.assert_called_once_with('mon-article', 'Anonyme', 'Espèce de connard', 'MASQUE', 'MOTS_INTERDITS')

    def test_pseudo_too_short_rejected(self):
        response = self.client.post(
            '/api/v1/public/cms/blog/mon-article/comments/',
            {'pseudo': 'A', 'text': 'Commentaire valide.'},
            format='json',
        )
        self.assertEqual(response.status_code, 400)

    def test_html_in_comment_is_stripped(self):
        with patch('marketing.views.create_blog_comment') as mock_create:
            mock_create.return_value = {'id': 'x', 'createdAt': None}
            self.client.post(
                '/api/v1/public/cms/blog/mon-article/comments/',
                {'pseudo': 'Visiteur', 'text': '<script>alert(1)</script>Bonjour'},
                format='json',
            )
            called_text = mock_create.call_args[0][2]
            self.assertNotIn('<script>', called_text)

    def test_rate_limited_after_too_many_comments(self):
        with patch('marketing.views.create_blog_comment') as mock_create:
            mock_create.return_value = {'id': 'x', 'createdAt': None}
            for _ in range(5):
                self.client.post(
                    '/api/v1/public/cms/blog/mon-article/comments/',
                    {'pseudo': 'Visiteur', 'text': 'Un commentaire tout à fait normal.'},
                    format='json',
                )
            response = self.client.post(
                '/api/v1/public/cms/blog/mon-article/comments/',
                {'pseudo': 'Visiteur', 'text': 'Encore un autre commentaire normal.'},
                format='json',
            )
        self.assertEqual(response.status_code, 429)

    @patch('marketing.views.list_blog_comments')
    def test_public_list_only_requests_visible_status(self, mock_list):
        mock_list.return_value = []
        self.client.get('/api/v1/public/cms/blog/mon-article/comments/')
        mock_list.assert_called_once_with(slug='mon-article', statuses=['VISIBLE'])

    @patch('marketing.views.report_blog_comment')
    def test_report_comment(self, mock_report):
        mock_report.return_value = 2
        response = self.client.post('/api/v1/public/cms/blog/mon-article/comments/abc123/report/')
        self.assertEqual(response.status_code, 200)
        self.assertEqual(response.json()['report_count'], 2)

    @patch('marketing.views.report_blog_comment')
    def test_report_unknown_comment_404(self, mock_report):
        mock_report.return_value = None
        response = self.client.post('/api/v1/public/cms/blog/mon-article/comments/ghost/report/')
        self.assertEqual(response.status_code, 404)


class PublicBlogLikeTests(APITestCase):
    def setUp(self):
        cache.clear()
        self.client = APIClient()

    @patch('marketing.views.get_blog_like_count')
    def test_get_like_count(self, mock_get):
        mock_get.return_value = 7
        response = self.client.get('/api/v1/public/cms/blog/mon-article/like/')
        self.assertEqual(response.status_code, 200)
        self.assertEqual(response.json()['like_count'], 7)

    @patch('marketing.views.adjust_blog_like_count')
    def test_like_increments(self, mock_adjust):
        mock_adjust.return_value = 8
        response = self.client.post('/api/v1/public/cms/blog/mon-article/like/', {'liked': True}, format='json')
        self.assertEqual(response.status_code, 200)
        mock_adjust.assert_called_once_with('mon-article', 1)

    @patch('marketing.views.adjust_blog_like_count')
    def test_unlike_decrements(self, mock_adjust):
        mock_adjust.return_value = 6
        response = self.client.post('/api/v1/public/cms/blog/mon-article/like/', {'liked': False}, format='json')
        self.assertEqual(response.status_code, 200)
        mock_adjust.assert_called_once_with('mon-article', -1)


class BlogCommentModerationViewSetTests(APITestCase):
    def setUp(self):
        self.marketing_user = User.objects.create(email='modo-mkt@sokensdigital.com', first_name='Marketing')
        _give_role(self.marketing_user, ROLE_RESPONSABLE_MARKETING_COM)
        self.outsider = User.objects.create(email='modo-dev@sokensdigital.com', first_name='Dev')
        _give_role(self.outsider, ROLE_DEVELOPER)
        self.client_marketing = APIClient()
        self.client_marketing.force_authenticate(user=self.marketing_user)
        self.client_outsider = APIClient()
        self.client_outsider.force_authenticate(user=self.outsider)

    @patch('marketing.views.list_blog_comments')
    def test_marketing_can_list_all_statuses(self, mock_list):
        mock_list.return_value = [{
            'id': '1', 'slug': 'a', 'pseudo': 'X', 'text': 'insulte', 'status': 'MASQUE',
            'flagReason': 'MOTS_INTERDITS', 'reportCount': 0, 'createdAt': None,
            'moderatedAt': None, 'moderatedBy': None,
        }]
        response = self.client_marketing.get('/api/v1/marketing/cms/blog-comments/')
        self.assertEqual(response.status_code, 200)
        self.assertEqual(response.json()[0]['status'], 'MASQUE')
        mock_list.assert_called_once_with(slug=None, statuses=None, limit=500)

    def test_outsider_forbidden(self):
        response = self.client_outsider.get('/api/v1/marketing/cms/blog-comments/')
        self.assertEqual(response.status_code, 403)

    def test_anonymous_forbidden(self):
        response = APIClient().get('/api/v1/marketing/cms/blog-comments/')
        self.assertIn(response.status_code, (401, 403))

    @patch('marketing.views.moderate_blog_comment')
    def test_approve_comment(self, mock_moderate):
        mock_moderate.return_value = True
        response = self.client_marketing.post(
            '/api/v1/marketing/cms/blog-comments/abc123/moderate/', {'status': 'VISIBLE'}, format='json',
        )
        self.assertEqual(response.status_code, 200)
        mock_moderate.assert_called_once_with('abc123', 'VISIBLE', self.marketing_user.email)

    @patch('marketing.views.moderate_blog_comment')
    def test_invalid_status_rejected(self, mock_moderate):
        response = self.client_marketing.post(
            '/api/v1/marketing/cms/blog-comments/abc123/moderate/', {'status': 'AUTRE'}, format='json',
        )
        self.assertEqual(response.status_code, 400)
        mock_moderate.assert_not_called()

    @patch('marketing.views.delete_blog_comment')
    def test_delete_comment(self, mock_delete):
        mock_delete.return_value = True
        response = self.client_marketing.delete('/api/v1/marketing/cms/blog-comments/abc123/')
        self.assertEqual(response.status_code, 204)

    @patch('marketing.views.delete_blog_comment')
    def test_outsider_cannot_delete_comment(self, mock_delete):
        response = self.client_outsider.delete('/api/v1/marketing/cms/blog-comments/abc123/')
        self.assertEqual(response.status_code, 403)
        mock_delete.assert_not_called()


class QuotePdfSendTests(APITestCase):
    """Le devis part en PDF joint (sans lien) et se télécharge en admin."""

    def setUp(self):
        from core.constants import ROLE_COMMERCIAL
        self.commercial = User.objects.create(email='com@sokensdigital.com', first_name='Com')
        self.commercial.roles.add(Role.objects.get_or_create(name=ROLE_COMMERCIAL)[0])
        self.client_c = APIClient()
        self.client_c.force_authenticate(user=self.commercial)
        self.lead = Lead.objects.create(company_name='ACME', email='client@acme.test', created_by=self.commercial) if hasattr(Lead, 'created_by') else Lead.objects.create(company_name='ACME', email='client@acme.test')
        self.quote = Quote.objects.create(lead=self.lead, created_by=self.commercial, client_name='ACME')
        QuoteLine.objects.create(quote=self.quote, service_title='Site vitrine', quantity=Decimal('1'), unit_price=Decimal('500000'))

    def test_send_attaches_pdf_without_link(self):
        from unittest.mock import patch as _patch
        with _patch('core.mailer.send_mail', return_value=True) as fake_send:
            res = self.client_c.post(f'/api/v1/marketing/quotes/{self.quote.id}/send/', {}, format='json')
        self.assertEqual(res.status_code, 200, res.content)
        args, kwargs = fake_send.call_args
        self.assertEqual(args[0], 'client@acme.test')
        self.assertNotIn('/devis/', args[2])
        attachment = kwargs['attachments'][0]
        self.assertEqual(attachment.filename, f'Devis-{self.quote.quote_number}.pdf')
        self.assertEqual(attachment.mimetype, 'application/pdf')

    def test_sent_quote_can_be_resent(self):
        """Un devis déjà envoyé se renvoie (mail perdu, nouvelle adresse) ; un
        devis accepté, lui, est figé."""
        from unittest.mock import patch as _patch
        self.quote.status = Quote.Status.ENVOYE
        self.quote.save()
        with _patch('core.mailer.send_mail', return_value=True) as fake_send:
            res = self.client_c.post(f'/api/v1/marketing/quotes/{self.quote.id}/send/', {}, format='json')
        self.assertEqual(res.status_code, 200, res.content)
        fake_send.assert_called_once()

        self.quote.status = Quote.Status.ACCEPTE
        self.quote.save()
        res = self.client_c.post(f'/api/v1/marketing/quotes/{self.quote.id}/send/', {}, format='json')
        self.assertEqual(res.status_code, 400)
        self.assertIn('accepté', res.data['detail'])

    def test_email_is_the_editable_template_naming_the_quote(self):
        from unittest.mock import patch as _patch
        with _patch('core.mailer.send_mail', return_value=True) as fake_send:
            self.client_c.post(f'/api/v1/marketing/quotes/{self.quote.id}/send/', {}, format='json')
        self.assertIn(self.quote.quote_number, fake_send.call_args[0][2])
        self.assertEqual(fake_send.call_args.kwargs['template_key'], 'quote_send')

    def test_failed_email_is_reported(self):
        """Un mail qui ne part pas doit être signalé à l'admin (email_warning),
        pas noyé dans une réponse « envoyé » sans réserve."""
        from unittest.mock import patch as _patch
        with _patch('core.mailer.send_mail', return_value=False):
            res = self.client_c.post(f'/api/v1/marketing/quotes/{self.quote.id}/send/', {}, format='json')
        self.assertEqual(res.status_code, 200, res.content)
        self.assertIn('client@acme.test', res.data['email_warning'])

    def test_pdf_template_renders_quote(self):
        """Le gabarit réel (sans WeasyPrint) : numéro, objet, ligne et total."""
        from marketing.quote_pdf import render_quote_html
        self.quote.subject = 'Refonte du site'
        self.quote.save()
        html = render_quote_html(self.quote)
        # Mêmes trois pages que l'aperçu de l'admin, objet avant la formule d'appel.
        self.assertEqual(html.count('class="page"'), 3)
        self.assertLess(html.index('OBJET :'), html.index('Cher partenaire'))
        self.assertIn(self.quote.quote_number, html)
        self.assertIn('Refonte du site', html)
        self.assertIn('Site vitrine', html)
        self.assertIn('500', html)

    def test_admin_can_download_pdf(self):
        res = self.client_c.get(f'/api/v1/marketing/quotes/{self.quote.id}/pdf/')
        self.assertEqual(res.status_code, 200)
        self.assertEqual(res['Content-Type'], 'application/pdf')
        self.assertIn('attachment', res['Content-Disposition'])
        self.assertEqual(APIClient().get(f'/api/v1/marketing/quotes/{self.quote.id}/pdf/').status_code, 401)


class LeadDocumentsTests(APITestCase):
    """Documents d'un lead : consultables durablement, non falsifiables."""

    def setUp(self):
        from core.constants import ROLE_RESPONSABLE_MARKETING_COM
        self.user = User.objects.create(email='mkt@sokensdigital.com', first_name='Mkt')
        self.user.roles.add(Role.objects.get_or_create(name=ROLE_RESPONSABLE_MARKETING_COM)[0])
        self.api = APIClient()
        self.api.force_authenticate(user=self.user)
        self.lead = Lead.objects.create(company_name='ACME', email='a@acme.test')

    def test_upload_then_fresh_link_on_each_read(self):
        from django.core.files.uploadedfile import SimpleUploadedFile
        with patch('core.storage.upload_lead_document', return_value=f'leads/{self.lead.pk}/x.pdf'), \
                patch('core.storage.sign_private_path', return_value='https://signed.test/fresh') as sign:
            res = self.api.post(
                f'/api/v1/marketing/leads/{self.lead.pk}/documents/',
                {'file': SimpleUploadedFile('brief.pdf', b'%PDF-1.4', content_type='application/pdf')},
                format='multipart',
            )
            self.assertEqual(res.status_code, 201, res.content)
            doc = res.json()['documents'][0]
            self.assertEqual(doc['name'], 'brief.pdf')
            self.assertEqual(doc['url'], 'https://signed.test/fresh')
            self.assertNotIn('path', doc)
            sign.assert_called_with(f'leads/{self.lead.pk}/x.pdf')

    def test_client_cannot_inject_paths_or_urls(self):
        self.lead.documents = [{'id': 'doc-1', 'name': 'a.pdf', 'path': f'leads/{self.lead.pk}/a.pdf'}]
        self.lead.save()
        res = self.api.patch(f'/api/v1/marketing/leads/{self.lead.pk}/', {'documents': [
            {'id': 'doc-1', 'name': 'a.pdf', 'path': 'clients/autre/secret.pdf'},
            {'id': 'evil', 'name': 'x', 'path': 'clients/autre/secret.pdf'},
        ]}, format='json')
        self.assertEqual(res.status_code, 200, res.content)
        self.lead.refresh_from_db()
        self.assertEqual(self.lead.documents, [{'id': 'doc-1', 'name': 'a.pdf', 'path': f'leads/{self.lead.pk}/a.pdf'}])
        # Retrait : autorisé.
        self.api.patch(f'/api/v1/marketing/leads/{self.lead.pk}/', {'documents': []}, format='json')
        self.lead.refresh_from_db()
        self.assertEqual(self.lead.documents, [])

    def test_resign_only_exact_prefix_on_configured_host(self):
        import os
        from core.storage import resign_stored_url
        host = 'https://proj.supabase.co'
        ok = f'{host}/storage/v1/object/sign/demandes-projet/REF-1/2026/11/a.pdf?token=old'
        with patch.dict(os.environ, {'SUPABASE_URL': host}), \
                patch('core.storage._sign_private_url', return_value='https://signed.test/new') as sign:
            self.assertEqual(resign_stored_url(ok, 'demandes-projet', 'REF-1/'), 'https://signed.test/new')
            for bad in (
                f'{host}/storage/v1/object/sign/demandes-projet/REF-2/a.pdf?token=t',          # autre lead
                f'{host}/storage/v1/object/sign/pieces_jointes/REF-1/a.pdf?token=t',           # autre bucket
                'https://evil.co/storage/v1/object/sign/demandes-projet/REF-1/a.pdf?token=t',  # autre hôte
                f'{host}/storage/v1/object/sign/demandes-projet/REF-1/../REF-2/a.pdf',          # traversée
                f'{host}/storage/v1/object/sign/demandes-projet/REF-1/%252e%252e/x.pdf',        # double encodage
            ):
                self.assertEqual(resign_stored_url(bad, 'demandes-projet', 'REF-1/'), bad)
            self.assertEqual(sign.call_count, 1)


class QuoteSettingsTaxRatesTests(APITestCase):
    """TPS et CSS dans les paramètres des devis : gérant, comptabilité, Super-Admin."""

    def _client(self, role=None, gerant=False):
        user = User.objects.create(email=f'{role or "g"}{User.objects.count()}@x.dev', is_gerant=gerant)
        if role:
            user.roles.add(Role.objects.get_or_create(name=role)[0])
        api = APIClient()
        api.force_authenticate(user=user)
        return api

    def test_rates_editable_by_accounting_and_gerant_only(self):
        from core.constants import ROLE_COMMERCIAL, ROLE_COMPTABLE
        from finance.models import FinanceSettings
        url = '/api/v1/marketing/quote-settings/'
        self.assertEqual(self._client(ROLE_COMMERCIAL).patch(url, {'css_rate': '0.02'}, format='json').status_code, 400)
        res = self._client(ROLE_COMPTABLE).patch(url, {'css_rate': '0.015', 'vat_rate': '0.16'}, format='json')
        self.assertEqual(res.status_code, 200, res.content)
        self.assertEqual(res.json()['css_rate'], '0.015')
        self.assertEqual(FinanceSettings.load().vat_rate, Decimal('0.16'))
        self.assertEqual(self._client(gerant=True).patch(url, {'css_rate': '0.01'}, format='json').status_code, 200)

    def test_new_quote_uses_current_rates(self):
        from core.constants import ROLE_COMMERCIAL
        from finance.models import FinanceSettings
        fs = FinanceSettings.load()
        fs.css_rate = Decimal('0.02')
        fs.save()
        api = self._client(ROLE_COMMERCIAL)
        res = api.post('/api/v1/marketing/quotes/', {
            'client_name': 'X', 'lines': [{'service_title': 'A', 'quantity': '1', 'unit_price': '1000'}],
        }, format='json')
        self.assertEqual(res.status_code, 201, res.content)
        self.assertEqual(res.json()['css_rate'], '0.020')
        self.assertEqual(res.json()['total_ttc'], '1020.00')

class SpecificationPdfSendTests(TestCase):
    """Cahier des charges : PDF joint à l'e-mail, modèle specification_send."""

    def setUp(self):
        from marketing.models import Specification, SpecificationLine
        self.user = User.objects.create(email='spec-send@sokensdigital.com')
        _give_role(self.user, ROLE_RESPONSABLE_MARKETING_COM)
        self.spec = Specification.objects.create(spec_type='FONCTIONNEL', title='Portail RH', client_name='ACME')
        SpecificationLine.objects.create(specification=self.spec, interface_name='Connexion', objective='Accès sécurisé\nMot de passe oublié')
        self.client_s = APIClient()
        self.client_s.force_authenticate(user=self.user)

    def test_html_contains_title_and_lines(self):
        from marketing.specification_pdf import render_specification_html
        html = render_specification_html(self.spec)
        for text in ('Portail RH', self.spec.spec_number, 'Connexion', 'Mot de passe oublié'):
            self.assertIn(text, html)

    def test_send_attaches_pdf(self):
        from unittest.mock import patch as _patch
        with _patch('marketing.specification_pdf.build_specification_pdf', return_value=b'%PDF cdc'), \
                _patch('core.mailer.send_mail', return_value=True) as fake_send:
            res = self.client_s.post('/api/v1/marketing/documents/send-email/', {
                'document_type': 'CAHIER_DES_CHARGES', 'document_id': str(self.spec.id),
                'recipient_emails': ['client@acme.test'], 'message': '',
            }, format='json')
        self.assertEqual(res.status_code, 200, res.content)
        self.assertEqual(res.data['sent_count'], 1)
        kwargs = fake_send.call_args.kwargs
        self.assertEqual(kwargs['template_key'], 'specification_send')
        self.assertEqual(kwargs['attachments'][0].filename, f'Cahier-des-charges-{self.spec.spec_number}.pdf')

    def test_unknown_spec_is_404(self):
        res = self.client_s.post('/api/v1/marketing/documents/send-email/', {
            'document_type': 'CAHIER_DES_CHARGES', 'document_id': 'pas-un-uuid', 'recipient_emails': ['a@b.test'],
        }, format='json')
        self.assertEqual(res.status_code, 404)
