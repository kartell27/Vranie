"""Сквозная проверка чата лобби по WebSocket.

Запускается внутри контейнера бэкенда:
    docker compose exec backend python tools/ws_smoke.py
"""

import asyncio
import json
import urllib.error
import urllib.request

import websockets

BASE_HTTP = "http://backend:8000"
BASE_WS = "ws://backend:8000"


def api(method: str, path: str, body: dict | None = None, token: str | None = None):
    data = json.dumps(body).encode() if body is not None else None
    request = urllib.request.Request(BASE_HTTP + path, data=data, method=method)
    if body is not None:
        request.add_header("Content-Type", "application/json")
    if token is not None:
        request.add_header("Authorization", "Bearer " + token)
    with urllib.request.urlopen(request) as response:
        raw = response.read()
        return json.loads(raw) if raw else {}, response.status


async def next_of_type(ws, event_type: str) -> dict:
    """Читает события, пока не встретит нужный тип (остальные пропускает)."""
    while True:
        data = json.loads(await ws.recv())
        if data.get("type") == event_type:
            return data


async def main() -> None:
    # готовим двух участников (регистрация может уже существовать)
    for username in ("ws_alice", "ws_bob"):
        try:
            api("POST", "/auth/register", {"username": username, "password": "secret123"})
        except urllib.error.HTTPError:
            pass
    alice, _ = api("POST", "/auth/login", {"username": "ws_alice", "password": "secret123"})
    bob, _ = api("POST", "/auth/login", {"username": "ws_bob", "password": "secret123"})

    # alice создаёт лобби, bob входит
    lobby, _ = api("POST", "/lobbies", {"max_players": 4}, token=alice["access_token"])
    lobby_id = lobby["id"]
    api("POST", f"/lobbies/{lobby_id}/join", token=bob["access_token"])

    # оба подключаются по WebSocket
    async with (
        websockets.connect(f"{BASE_WS}/ws/lobbies/{lobby_id}?token={alice['access_token']}") as ws_a,
        websockets.connect(f"{BASE_WS}/ws/lobbies/{lobby_id}?token={bob['access_token']}") as ws_b,
    ):
        # каждый получает историю; alice дополнительно видит событие входа bob
        history_a = await next_of_type(ws_a, "history")
        history_b = await next_of_type(ws_b, "history")
        joined_b = None
        while joined_b is None or joined_b["username"] != "ws_bob":
            joined_b = await next_of_type(ws_a, "user_joined")
        print("1) история и события подключения: ок")

        # alice пишет сообщение, bob должен получить его сразу
        await ws_a.send(json.dumps({"type": "message", "text": "привет, bob!"}))
        msg = await next_of_type(ws_b, "message")
        assert msg["username"] == "ws_alice" and msg["text"] == "привет, bob!", msg
        print("2) сообщение дошло до второго участника: ок")

        # bob отвечает, alice получает (эхо своего сообщения пропускаем)
        await ws_b.send(json.dumps({"type": "message", "text": "привет, alice!"}))
        msg = None
        while msg is None or msg.get("username") != "ws_bob":
            msg = await next_of_type(ws_a, "message")
        assert msg["text"] == "привет, alice!", msg
        print("3) ответ дошёл обратно: ок")

        # готовность транслируется событием
        api("POST", f"/lobbies/{lobby_id}/ready", token=bob["access_token"])
        event = await next_of_type(ws_a, "ready")
        assert event["username"] == "ws_bob" and event["is_ready"], event
        print("4) событие готовности: ок")

        # сообщение сохранилось в базе: у нового подключения оно есть в истории
        async with websockets.connect(
            f"{BASE_WS}/ws/lobbies/{lobby_id}?token={alice['access_token']}"
        ) as ws_c:
            history = await next_of_type(ws_c, "history")
            texts = [m["text"] for m in history["messages"]]
            assert "привет, bob!" in texts and "привет, alice!" in texts, texts
        print("5) история чата восстановилась из базы: ок")

    print("ВСЕ ПРОВЕРКИ ЧАТА ПРОЙДЕНЫ")


if __name__ == "__main__":
    asyncio.run(main())
