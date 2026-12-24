from django.conf import settings
from django.core.management.commands.runserver import Command as RunserverCommand


class Command(RunserverCommand):
    # "python manage.py runserver" chạy Order Service ở cổng riêng (mặc định 8002).
    default_port = settings.ORDER_SERVICE_PORT
