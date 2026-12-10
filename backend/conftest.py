# Общие настройки pytest: путь к коду и фикстура сессии базы с откатом.

import pytest
from sqlalchemy.orm import Session

from app.db import engine


@pytest.fixture()
def db():
    """Сессия базы внутри транзакции: после теста всё откатывается."""
    connection = engine.connect()
    transaction = connection.begin()
    session = Session(bind=connection)
    try:
        yield session
    finally:
        session.close()
        transaction.rollback()
        connection.close()
