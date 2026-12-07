from django.urls import path, include
from rest_framework.routers import DefaultRouter
from treasury.views import (
    CashEntryViewSet,
    BankEntryViewSet,
    CapitalContributionViewSet,
    DisbursementRequestPDFViewSet,
    capital_liquidity_view,
    cash_balance_view,
)

router = DefaultRouter()
router.register(r'cash-entries', CashEntryViewSet, basename='cash-entry')
router.register(r'bank-entries', BankEntryViewSet, basename='bank-entry')
router.register(r'capital-contributions', CapitalContributionViewSet, basename='capital-contribution')
router.register(r'disbursement-pdf', DisbursementRequestPDFViewSet, basename='disbursement-pdf')

app_name = 'treasury'

urlpatterns = [
    path('capital-liquidity/', capital_liquidity_view, name='capital-liquidity'),
    path('cash-balance/', cash_balance_view, name='cash-balance'),
    path('', include(router.urls)),
]
