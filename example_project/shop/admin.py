from django.contrib import admin

from django_ask_ai.surfaces.admin import AskAdminMixin

from .models import Customer, Order, OrderLine, Product, Shipment


@admin.register(Order)
class OrderAdmin(AskAdminMixin, admin.ModelAdmin):
    list_display = ("id", "customer", "status", "total", "placed_at")
    list_filter = ("status",)


@admin.register(Customer)
class CustomerAdmin(AskAdminMixin, admin.ModelAdmin):
    list_display = ("name", "country", "created_at")


admin.site.register(Product)
admin.site.register(OrderLine)
admin.site.register(Shipment)
