from django.urls import path
from . import views

urlpatterns = [
    path("reports/sync", views.sync_view, name="sync"),
    path("reports/summary", views.summary_view, name="summary"),
    path("reports/inventory", views.inventory_view, name="inventory"),
    path("reports/products", views.product_report, name="product-report"),
    path("reports/products/<int:product_id>", views.product_report_detail, name="product-report-detail"),
    path("reports/orders", views.order_report, name="order-report"),
    path("reports/orders/<int:order_id>", views.order_report_detail, name="order-report-detail"),
    path("reports/costs", views.cost_list, name="cost-list"),
    path("reports/costs/<int:product_id>", views.cost_detail, name="cost-detail"),
    path("reports/expenses", views.expense_list, name="expense-list"),
    path("reports/expenses/<int:expense_id>", views.expense_detail, name="expense-detail"),
]
