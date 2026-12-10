from fastapi import Depends, FastAPI
from fastapi.middleware.cors import CORSMiddleware

from app import auth, games, lobby, schemas, social, stats, ws
from app.deps import get_current_user
from app.models import User

app = FastAPI(title="Враньё API")

# dev: фронтенд на другом порту, поэтому разрешаем кросс-доменные запросы
app.add_middleware(
    CORSMiddleware,
    allow_origins=["*"],
    allow_methods=["*"],
    allow_headers=["*"],
)

app.include_router(auth.router)
app.include_router(lobby.router)
app.include_router(games.router)
app.include_router(social.router)
app.include_router(stats.router)
app.include_router(ws.router)


@app.get("/health")
def health():
    return {"status": "ok"}


@app.get("/users/me", response_model=schemas.UserOut)
def read_me(current_user: User = Depends(get_current_user)):
    """Профиль текущего пользователя. Ручка для проверки авторизации."""
    return current_user
