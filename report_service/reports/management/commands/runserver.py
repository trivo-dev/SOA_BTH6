from django.conf import settings
from django.core.management.commands.runserver import Command as RunserverCommand


class Command(RunserverCommand):
    # "python manage.py runserver" chạy Report Service ở cổng riêng (mặc định 8003).
    default_port = settings.REPORT_SERVICE_PORT
