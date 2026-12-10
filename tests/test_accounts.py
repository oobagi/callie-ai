import pytest
from django.contrib.auth import get_user_model
from django.db import IntegrityError


@pytest.mark.django_db
def test_email_unique_ignoring_case():
    User = get_user_model()
    User.objects.create_user(username="a", email="cook@example.com", password="x")
    with pytest.raises(IntegrityError):
        User.objects.create_user(username="b", email="COOK@Example.com", password="x")


@pytest.mark.django_db
def test_email_saved_normalized():
    user = get_user_model().objects.create_user(
        username="a", email="  Cook@Example.COM ", password="x"
    )
    user.refresh_from_db()
    assert user.email == "cook@example.com"


def test_custom_user_model():
    assert get_user_model()._meta.label == "accounts.User"
