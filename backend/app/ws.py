"""WebSocket: чаты и события лобби в реальном времени."""

from fastapi import APIRouter, WebSocket, WebSocketDisconnect

from app import models, security
from app.db import SessionLocal

router = APIRouter()


class LobbyHub:
    """Хранит активные WebSocket-подключения по лобби и рассылает события."""

    def __init__(self) -> None:
        self.rooms: dict[int, set[WebSocket]] = {}

    async def connect(self, lobby_id: int, websocket: WebSocket) -> None:
        await websocket.accept()
        self.rooms.setdefault(lobby_id, set()).add(websocket)

    def disconnect(self, lobby_id: int, websocket: WebSocket) -> None:
        room = self.rooms.get(lobby_id)
        if room is not None:
            room.discard(websocket)
            if not room:
                self.rooms.pop(lobby_id, None)

    async def broadcast(self, lobby_id: int, message: dict) -> None:
        for websocket in list(self.rooms.get(lobby_id, ())):
            try:
                await websocket.send_json(message)
            except Exception:
                pass  # отвалившееся соединение почистится на disconnect


hub = LobbyHub()


def _user_from_token(token: str | None) -> models.User | None:
    """Достаёт пользователя из access-токена, переданного в строке подключения."""
    if not token:
        return None
    try:
        user_id = security.decode_access_token(token)
    except Exception:
        return None
    with SessionLocal() as db:
        return db.get(models.User, user_id)


@router.websocket("/ws/lobbies/{lobby_id}")
async def lobby_ws(websocket: WebSocket, lobby_id: int, token: str | None = None) -> None:
    user = _user_from_token(token)
    if user is None:
        await websocket.close(code=4401)
        return

    with SessionLocal() as db:
        lobby = db.get(models.Lobby, lobby_id)
        member = db.get(models.LobbyPlayer, (lobby_id, user.id))
    if lobby is None or member is None:
        await websocket.close(code=4404)
        return

    await hub.connect(lobby_id, websocket)

    # последние 50 сообщений чата, чтобы новичок видел контекст
    with SessionLocal() as db:
        rows = (
            db.query(models.ChatMessage, models.User.username)
            .join(models.User, models.User.id == models.ChatMessage.user_id)
            .filter(models.ChatMessage.lobby_id == lobby_id)
            .order_by(models.ChatMessage.id.desc())
            .limit(50)
            .all()
        )
    history = [
        {
            "type": "message",
            "username": username,
            "text": message.text,
            "created_at": message.created_at.isoformat(),
        }
        for message, username in reversed(rows)
    ]
    await websocket.send_json({"type": "history", "messages": history})
    await hub.broadcast(lobby_id, {"type": "user_joined", "username": user.username})

    try:
        while True:
            data = await websocket.receive_json()
            if data.get("type") != "message":
                continue
            text = str(data.get("text", "")).strip()
            if not text or len(text) > 1000:
                continue
            with SessionLocal() as db:
                message = models.ChatMessage(lobby_id=lobby_id, user_id=user.id, text=text)
                db.add(message)
                db.commit()
                db.refresh(message)
                created_at = message.created_at.isoformat()
            await hub.broadcast(
                lobby_id,
                {"type": "message", "username": user.username, "text": text, "created_at": created_at},
            )
    except WebSocketDisconnect:
        hub.disconnect(lobby_id, websocket)
        await hub.broadcast(lobby_id, {"type": "user_left", "username": user.username})
