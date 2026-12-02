import pytest
from fastapi.testclient import TestClient

from hexmander.api.main import app
from hexmander.db import connect


@pytest.fixture(scope="session")
def conn():
    with connect(autocommit=True) as c:
        yield c


@pytest.fixture(scope="session")
def client():
    with TestClient(app) as c:
        yield c
