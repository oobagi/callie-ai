from django.apps import AppConfig


class AccountsConfig(AppConfig):
    name = "accounts"

    def ready(self):
        from allauth.account.signals import email_confirmed

        from .services import finish_email_change

        def on_email_confirmed(sender, request, email_address, **kwargs):
            finish_email_change(email_address)

        email_confirmed.connect(on_email_confirmed, weak=False, dispatch_uid="finish_email_change")
