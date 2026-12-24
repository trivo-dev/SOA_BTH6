from django.urls import path

from . import views

urlpatterns = [
    path("orders", views.OrderListView.as_view(), name="order-list"),
    path("order_items", views.OrderItemsCreateView.as_view(), name="order-items-create"),
    path("orders/<int:order_id>", views.OrderDetailView.as_view(), name="order-detail"),
    path("orders/<int:order_id>/status", views.OrderStatusView.as_view(), name="order-status"),
    path("orders/<int:order_id>/items", views.OrderItemListView.as_view(), name="order-item-list"),
    path("orders/<int:order_id>/items/<int:item_id>", views.OrderItemDetailView.as_view(), name="order-item-detail"),
]
