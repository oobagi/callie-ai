import pytest
from django.contrib.auth import get_user_model
from django.db import connection

from accounts.models import Household


@pytest.fixture(autouse=True)
def empty_queue(request):
    """Transactional tests don't flush procrastinate's unmanaged tables, so clear them."""
    yield
    if request.node.get_closest_marker("django_db"):
        with connection.cursor() as cursor:
            cursor.execute("TRUNCATE procrastinate_jobs, procrastinate_workers CASCADE")


def make_household(name="home", timezone="America/Los_Angeles"):
    user = get_user_model().objects.create_user(username=name, email=f"{name}@example.com")
    return Household.objects.create(owner=user, name=name, timezone=timezone)


@pytest.fixture
def home():
    return make_household()


@pytest.fixture
def other():
    return make_household("other")
