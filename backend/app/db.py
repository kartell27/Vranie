import os

from sqlalchemy import create_engine
from sqlalchemy.orm import sessionmaker

# Строка подключения берётся из переменной окружения.
# В docker-compose она ведёт на контейнер db, локально на localhost.
DATABASE_URL = os.getenv(
    "DATABASE_URL",
    "postgresql+psycopg://vranie:vranie@localhost:5432/vranie",
)

# engine это «мост» к базе, через него идут все запросы
engine = create_engine(DATABASE_URL)

# фабрика сессий: одна сессия = одно подключение для пачки запросов
SessionLocal = sessionmaker(bind=engine)
