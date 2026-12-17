import { useCallback, useEffect, useRef, useState } from "react";

const API = `http://${location.hostname}:8000`;
const WS = `ws://${location.hostname}:8000`;

const RANKS = ["7", "8", "9", "10", "J", "Q", "K", "A"];
const SUITS = ["♠", "♥", "♦", "♣"];
const cardName = (id: number) =>
  `${RANKS[Math.floor((id - 1) / 4)]}${SUITS[(id - 1) % 4]}`;

async function api(path: string, options: any = {}) {
  const token = localStorage.getItem("access");
  const headers: any = { "Content-Type": "application/json", ...(options.headers || {}) };
  if (token) headers.Authorization = `Bearer ${token}`;
  const res = await fetch(API + path, { ...options, headers });
  if (res.status === 204) return null;
  const body = await res.json().catch(() => null);
  if (!res.ok) throw new Error(body?.detail || `ошибка ${res.status}`);
  return body;
}

type View = "lobbies" | "lobby" | "game" | "messages" | "leaderboard" | "profile";

export default function App() {
  const [me, setMe] = useState<any>(null);
  const [view, setView] = useState<View>("lobbies");
  const [lobbyId, setLobbyId] = useState<number | null>(null);
  const [gameId, setGameId] = useState<number | null>(null);
  const [gameMode, setGameMode] = useState<"player" | "spectator">("player");
  const [error, setError] = useState("");

  useEffect(() => {
    const token = localStorage.getItem("access");
    if (!token) return;
    api("/users/me")
      .then(setMe)
      .catch(() => localStorage.removeItem("access"));
  }, []);

  if (!me)
    return <AuthScreen onAuth={(user) => { setMe(user); setError(""); }} />;

  if (view === "messages")
    return <MessagesScreen onBack={() => setView("lobbies")} />;

  if (view === "leaderboard")
    return <LeaderboardScreen onBack={() => setView("lobbies")} />;

  if (view === "profile")
    return <ProfileScreen me={me} onBack={() => setView("lobbies")} />;

  if (view === "lobby" && lobbyId !== null)
    return (
      <LobbyRoom
        id={lobbyId}
        me={me}
        onExit={() => setView("lobbies")}
        onGameStart={(gid) => { setGameId(gid); setGameMode("player"); setView("game"); }}
      />
    );

  if (view === "game" && gameId !== null)
    return (
      <GameTable
        id={gameId}
        me={me}
        mode={gameMode}
        onExit={() => { setGameId(null); setView("lobbies"); }}
      />
    );

  return (
    <LobbyList
      me={me}
      error={error}
      onError={setError}
      onOpen={(id) => { setLobbyId(id); setView("lobby"); }}
      onWatch={(gid) => { setGameId(gid); setGameMode("spectator"); setView("game"); }}
      onOpenMessages={() => setView("messages")}
      onOpenLeaderboard={() => setView("leaderboard")}
      onOpenProfile={() => setView("profile")}
      onLogout={() => { localStorage.clear(); setMe(null); }}
    />
  );
}

/* ---------- Вход и регистрация ---------- */

function AuthScreen({ onAuth }: { onAuth: (user: any) => void }) {
  const [username, setUsername] = useState("");
  const [password, setPassword] = useState("");
  const [error, setError] = useState("");

  const submit = async (mode: "login" | "register") => {
    setError("");
    try {
      if (mode === "register") {
        await api("/auth/register", {
          method: "POST",
          body: JSON.stringify({ username, password }),
        });
      }
      const tokens = await api("/auth/login", {
        method: "POST",
        body: JSON.stringify({ username, password }),
      });
      localStorage.setItem("access", tokens.access_token);
      localStorage.setItem("refresh", tokens.refresh_token);
      onAuth(await api("/users/me"));
    } catch (e: any) {
      setError(e.message);
    }
  };

  return (
    <div className="center">
      <div className="panel">
        <h1>Враньё</h1>
        <input placeholder="логин" value={username} onChange={(e) => setUsername(e.target.value)} />
        <input placeholder="пароль" type="password" value={password} onChange={(e) => setPassword(e.target.value)} />
        {error && <div className="error">{error}</div>}
        <div className="row">
          <button onClick={() => submit("login")}>Войти</button>
          <button onClick={() => submit("register")}>Регистрация</button>
        </div>
      </div>
    </div>
  );
}

/* ---------- Список лобби ---------- */

function LobbyList({ me, error, onError, onOpen, onWatch, onOpenMessages, onOpenLeaderboard, onOpenProfile, onLogout }: any) {
  const [lobbies, setLobbies] = useState<any[]>([]);
  const [games, setGames] = useState<any[]>([]);

  const refresh = useCallback(() => {
    api("/lobbies").then(setLobbies).catch((e) => onError(e.message));
    api("/games").then(setGames).catch(() => {});
  }, []);

  useEffect(() => {
    refresh();
    const t = setInterval(refresh, 3000);
    return () => clearInterval(t);
  }, [refresh]);

  const create = async () => {
    onError("");
    try {
      const lobby = await api("/lobbies", {
        method: "POST",
        body: JSON.stringify({ max_players: 6 }),
      });
      onOpen(lobby.id);
    } catch (e: any) {
      onError(e.message);
    }
  };

  return (
    <div className="center">
      <div className="panel wide">
        <div className="row between">
          <h1>Лобби</h1>
          <div>
            <span className="muted">{me.username} </span>
            <button onClick={onOpenProfile}>Профиль</button>{" "}
            <button onClick={onOpenLeaderboard}>Рейтинг</button>{" "}
            <button onClick={onOpenMessages}>Сообщения</button>{" "}
            <button onClick={onLogout}>Выйти</button>
          </div>
        </div>
        {error && <div className="error">{error}</div>}
        <button onClick={create}>Создать лобби</button>
        <div className="list">
          {lobbies.length === 0 && <div className="muted">открытых лобби нет</div>}
          {lobbies.map((l) => (
            <div key={l.id} className="row between item">
              <span>
                #{l.id}, владелец {l.owner} ({l.players_count}/{l.max_players})
              </span>
              <button
                onClick={async () => {
                  onError("");
                  try {
                    await api(`/lobbies/${l.id}/join`, { method: "POST" });
                    onOpen(l.id);
                  } catch (e: any) {
                    onError(e.message);
                  }
                }}
              >
                Войти
              </button>
            </div>
          ))}
        </div>

        <h2>Партии в эфире</h2>
        <div className="list">
          {games.length === 0 && <div className="muted">сейчас никто не играет</div>}
          {games.map((g) => (
            <div key={g.id} className="row between item">
              <span>
                #{g.id}: {g.players.join(", ")} (зрителей: {g.spectators_count})
              </span>
              <button
                onClick={async () => {
                  onError("");
                  try {
                    await api(`/games/${g.id}/spectate`, { method: "POST" });
                    onWatch(g.id);
                  } catch (e: any) {
                    onError(e.message);
                  }
                }}
              >
                Смотреть
              </button>
            </div>
          ))}
        </div>
      </div>
    </div>
  );
}

/* ---------- Комната лобби с чатом ---------- */

function LobbyRoom({ id, me, onExit, onGameStart }: any) {
  const [lobby, setLobby] = useState<any>(null);
  const [messages, setMessages] = useState<any[]>([]);
  const [text, setText] = useState("");
  const [error, setError] = useState("");
  const wsRef = useRef<WebSocket | null>(null);
  const chatRef = useRef<HTMLDivElement>(null);

  useEffect(() => {
    const load = () => api(`/lobbies/${id}`).then(setLobby).catch(() => {});
    load();
    const t = setInterval(load, 2000);
    return () => clearInterval(t);
  }, [id]);

  useEffect(() => {
    const token = localStorage.getItem("access");
    const ws = new WebSocket(`${WS}/ws/lobbies/${id}?token=${token}`);
    wsRef.current = ws;
    ws.onmessage = (event) => {
      const data = JSON.parse(event.data);
      if (data.type === "history") setMessages(data.messages);
      if (data.type === "message") setMessages((m) => [...m, data]);
      if (data.type === "game_started") onGameStart(data.game_id);
    };
    return () => ws.close();
  }, [id]);

  useEffect(() => {
    chatRef.current?.scrollTo(0, chatRef.current.scrollHeight);
  }, [messages]);

  const send = () => {
    if (!text.trim()) return;
    wsRef.current?.send(JSON.stringify({ type: "message", text }));
    setText("");
  };

  const act = (fn: () => Promise<any>) => {
    setError("");
    fn().catch((e) => setError(e.message));
  };

  const isOwner = lobby?.players?.some((p: any) => p.is_owner && p.username === me.username);
  const allReady = lobby?.players?.every((p: any) => p.is_ready);
  const meReady = !!lobby?.players?.find((p: any) => p.username === me.username)?.is_ready;

  return (
    <div className="center">
      <div className="panel wide">
        <div className="row between">
          <h1>Лобби #{id}</h1>
          <button onClick={() => act(async () => { await api(`/lobbies/${id}/leave`, { method: "POST" }); onExit(); })}>
            Покинуть
          </button>
        </div>
        {error && <div className="error">{error}</div>}
        <div className="list">
          {lobby?.players?.map((p: any) => (
            <div key={p.username} className="item">
              {p.username}
              {p.is_owner ? " (владелец)" : ""}: {p.is_ready ? "готов" : "не готов"}
            </div>
          ))}
        </div>
        <div className="row">
          <button onClick={() => act(() => api(`/lobbies/${id}/ready`, { method: "POST" }))}>
            {meReady ? "Отменить готовность" : "Готов"}
          </button>
          {isOwner && (
            <button disabled={!allReady} onClick={() => act(() => api(`/lobbies/${id}/start`, { method: "POST" }))}>
              Начать игру
            </button>
          )}
        </div>
        <div className="chat" ref={chatRef}>
          {messages.map((m, i) => (
            <div key={i}>
              <b>{m.username}:</b> {m.text}
            </div>
          ))}
        </div>
        <div className="row">
          <input
            placeholder="сообщение"
            value={text}
            onChange={(e) => setText(e.target.value)}
            onKeyDown={(e) => e.key === "Enter" && send()}
          />
          <button onClick={send}>Отправить</button>
        </div>
      </div>
    </div>
  );
}

/* ---------- Сообщения и советы друзей ---------- */

function MessagesScreen({ onBack }: any) {
  const [items, setItems] = useState<any[]>([]);
  const [error, setError] = useState("");

  useEffect(() => {
    const load = () =>
      api("/messages/inbox").then(setItems).catch((e) => setError(e.message));
    load();
    const t = setInterval(load, 2000);
    return () => clearInterval(t);
  }, []);

  const answer = (id: number, believe: boolean) =>
    api(`/messages/${id}/reply`, {
      method: "POST",
      body: JSON.stringify({ believe }),
    }).catch((e) => setError(e.message));

  return (
    <div className="center">
      <div className="panel wide">
        <div className="row between">
          <h1>Сообщения</h1>
          <button onClick={onBack}>Назад</button>
        </div>
        {error && <div className="error">{error}</div>}
        <div className="list">
          {items.length === 0 && <div className="muted">сообщений нет</div>}
          {items.map((m) => (
            <div key={m.id} className="item">
              <div>
                <b>{m.from}</b>: {m.body}
                {m.kind === "hint_reply" && <span className="muted">, ответ на твой вопрос</span>}
              </div>
              {m.kind === "hint_request" && !m.answered && (
                <div className="row">
                  <button onClick={() => answer(m.id, true)}>Верю</button>
                  <button onClick={() => answer(m.id, false)}>Не верю</button>
                </div>
              )}
            </div>
          ))}
        </div>
      </div>
    </div>
  );
}

/* ---------- Рейтинг и статистика ---------- */

function LeaderboardScreen({ onBack }: any) {
  const [rows, setRows] = useState<any[]>([]);
  const [bluffs, setBluffs] = useState<any[]>([]);
  const [error, setError] = useState("");

  useEffect(() => {
    api("/leaderboard").then(setRows).catch((e) => setError(e.message));
    api("/bluff-stats").then(setBluffs).catch(() => {});
  }, []);

  const bluffByUser = Object.fromEntries(bluffs.map((b) => [b.username, b]));

  return (
    <div className="center">
      <div className="panel wide">
        <div className="row between">
          <h1>Рейтинг</h1>
          <button onClick={onBack}>Назад</button>
        </div>
        {error && <div className="error">{error}</div>}
        <div className="list">
          {rows.map((r, i) => (
            <div key={r.user_id} className="row between item">
              <span>
                {i + 1}. <b>{r.username}</b>: {r.rating}
                <span className="muted">
                  {" "}(партий: {r.games_played}, побед: {r.wins}, поражений: {r.losses})
                </span>
              </span>
              {bluffByUser[r.username] && bluffByUser[r.username].total_bluffs > 0 && (
                <span className="muted">
                  блефов: {bluffByUser[r.username].bluffs_success} успешных,{" "}
                  {bluffByUser[r.username].bluffs_caught} поймано
                </span>
              )}
            </div>
          ))}
        </div>
      </div>
    </div>
  );
}

function ProfileScreen({ me, onBack }: any) {
  const [stats, setStats] = useState<any>(null);
  const [error, setError] = useState("");

  useEffect(() => {
    api("/users/me/stats").then(setStats).catch((e) => setError(e.message));
  }, []);

  return (
    <div className="center">
      <div className="panel wide">
        <div className="row between">
          <h1>Профиль: {me.username}</h1>
          <button onClick={onBack}>Назад</button>
        </div>
        {error && <div className="error">{error}</div>}
        {!stats && <div className="muted">загрузка…</div>}
        {stats && (
          <>
            <div className="item">
              Рейтинг: <b>{stats.rating}</b>
              <span className="muted">
                {" "}(партий: {stats.games_played}, побед: {stats.wins}, поражений: {stats.losses})
              </span>
            </div>
            <div className="item">
              Блефы: {stats.bluffs_success} успешных, {stats.bluffs_caught} поймано
            </div>
            <h2>История рейтинга</h2>
            <div className="list">
              {stats.rating_history.length === 0 && (
                <div className="muted">сыгранных партий пока нет</div>
              )}
              {stats.rating_history.map((h: any) => (
                <div key={h.game_id} className="item">
                  Партия #{h.game_id}: {h.before} → {h.after}
                  {h.after > h.before ? " ▲" : h.after < h.before ? " ▼" : ""}
                </div>
              ))}
            </div>
          </>
        )}
      </div>
    </div>
  );
}

/* ---------- Игровой стол ---------- */

function GameTable({ id, me, mode, onExit }: any) {
  const [state, setState] = useState<any>(null);
  const [poll, setPoll] = useState<any>(null);
  const [replayData, setReplayData] = useState<any>(null);
  const [showReplay, setShowReplay] = useState(false);
  const [selected, setSelected] = useState<number[]>([]);
  const [rank, setRank] = useState(8);
  const [error, setError] = useState("");
  const [note, setNote] = useState("");
  const logRef = useRef<HTMLDivElement>(null);
  const spectator = mode === "spectator";

  // лог прокручиваем к последней строке
  useEffect(() => {
    logRef.current?.scrollTo(0, logRef.current.scrollHeight);
  }, [state?.log]);

  useEffect(() => {
    const load = () => {
      api(`/games/${id}`)
        .then((s) => {
          setState(s);
          if (s.status === "finished") setNote("Партия завершена");
        })
        .catch((e) => setError(e.message));
      api(`/games/${id}/polls/current`)
        .then(setPoll)
        .catch(() => setPoll(null));
      if (showReplay)
        api(`/games/${id}/replay`)
          .then(setReplayData)
          .catch(() => {});
    };
    load();
    const t = setInterval(load, 1500);
    return () => clearInterval(t);
  }, [id, showReplay]);

  const act = async (path: string, body?: any) => {
    setError("");
    setNote("");
    try {
      await api(`/games/${id}${path}`, {
        method: "POST",
        body: body ? JSON.stringify(body) : undefined,
      });
      setSelected([]);
      if (path === "/leave") onExit();
    } catch (e: any) {
      setError(e.message);
    }
  };

  const exit = () => {
    if (spectator) {
      api(`/games/${id}/spectate`, { method: "DELETE" }).finally(onExit);
    } else if (state?.status === "finished") {
      // партия кончилась: серверу выход сообщать не нужно
      onExit();
    } else {
      act("/leave");
    }
  };

  const askFriend = async () => {
    const username = window.prompt("Логин друга:");
    if (!username) return;
    try {
      await api(`/games/${id}/hints/ask`, {
        method: "POST",
        body: JSON.stringify({ username }),
      });
    } catch (e: any) {
      setError(e.message);
    }
  };

  const vote = (believe: boolean) =>
    api(`/games/${id}/polls/${poll.id}/vote`, {
      method: "POST",
      body: JSON.stringify({ believe }),
    }).catch((e) => setError(e.message));

  const toggle = (cardId: number) => {
    setSelected((s) => {
      const next = s.includes(cardId)
        ? s.filter((c) => c !== cardId)
        : s.length < 3
          ? [...s, cardId]
          : s;
      // ранг заявки по умолчанию совпадает с первой выбранной картой
      if (next.length > 0) setRank(Math.floor((next[0] - 1) / 4) + 1);
      return next;
    });
  };

  if (!state) return <div className="center muted">загрузка…</div>;

  const emptyPile = state.pile_count === 0;
  const hints = state.hints ?? { poll_used: false, friend_used: false };

  return (
    <div className="center">
      <div className="panel wide">
        <div className="row between">
          <h1>Партия #{id}</h1>
          <button onClick={exit}>{spectator ? "Перестать смотреть" : "Выйти"}</button>
        </div>
        {error && <div className="error">{error}</div>}
        {spectator && <div className="muted">режим наблюдателя</div>}
        {state.status === "finished" && (
          <div className="item result">
            Партия завершена. Проиграл: <b>{state.loser ?? "неизвестно"}</b>{" "}
            <button onClick={() => setShowReplay((s: boolean) => !s)}>
              {showReplay ? "Скрыть повтор" : "Повтор партии"}
            </button>
          </div>
        )}
        {showReplay && replayData && (
          <div className="list">
            {replayData.moves.map((m: any) => (
              <div key={m.n} className="item">
                {m.type === "check"
                  ? `${m.n}. ${m.username} проверяет: ${m.result === "truth" ? "правда, стопку забрал проверяющий" : "враньё, стопку забрал " + m.checked_user}`
                  : `${m.n}. ${m.username}: ${m.count} карт «${m.claim}», было: ${m.cards.join(", ") || "?"}`}
              </div>
            ))}
          </div>
        )}

        <div className="list">
          {state.players.map((p: any) => (
            <div key={p.user_id} className="item">
              {p.user_id === state.current_turn_user_id && state.status === "active" ? "▶ " : ""}
              {p.username}, карт: {p.cards_count}
              {p.status !== "playing" ? ` (${p.status === "left" ? "вышел" : "выбыл"})` : ""}
            </div>
          ))}
        </div>

        <div className="item">
          Стопка на столе: {state.pile_count} карт
          {state.claim_rank ? `, заявлено: ${state.claim_rank}` : ""}
        </div>

        {state.log && state.log.length > 0 && (
          <div className="chat log" ref={logRef}>
            {state.log.map((line: string, i: number) => (
              <div key={i}>{line}</div>
            ))}
          </div>
        )}

        {poll && (
          <div className="item">
            Опрос зрителей ({poll.status === "open" ? "идёт" : "закрыт"}): верю {poll.believe} / не верю{" "}
            {poll.not_believe}
            {poll.my_vote && <span className="muted">, ваш голос: {poll.my_vote === "believe" ? "верю" : "не верю"}</span>}
            {spectator && poll.status === "open" && !poll.my_vote && (
              <div className="row">
                <button onClick={() => vote(true)}>Верю</button>
                <button onClick={() => vote(false)}>Не верю</button>
              </div>
            )}
          </div>
        )}

        {state.status === "active" && state.is_player && (
          <>
            <div className="row">
              <label>заявка: </label>
              <select value={rank} onChange={(e) => setRank(Number(e.target.value))}>
                {RANKS.map((r, i) => (
                  <option key={r} value={i + 1}>{r}</option>
                ))}
              </select>
              <button
                disabled={!state.is_your_turn || selected.length === 0 || !emptyPile}
                onClick={() => act("/move", { card_ids: selected, claim_rank_id: rank })}
              >
                Ход
              </button>
              <button
                disabled={!state.is_your_turn || selected.length === 0 || emptyPile}
                onClick={() => act("/continue", { card_ids: selected })}
              >
                Продолжить
              </button>
              <button
                disabled={!state.is_your_turn || emptyPile}
                onClick={() => act("/check")}
              >
                Проверить
              </button>
            </div>
            <div className="row">
              <button
                disabled={!state.is_your_turn || emptyPile || hints.poll_used}
                onClick={() => act("/polls")}
              >
                {hints.poll_used ? "Зрителей спрошено" : "Спросить зрителей"}
              </button>
              <button
                disabled={!state.is_your_turn || hints.friend_used}
                onClick={askFriend}
              >
                {hints.friend_used ? "Друга спрошено" : "Спросить друга"}
              </button>
            </div>
            <div className="muted">{state.is_your_turn ? "ваш ход" : "ожидайте хода"}</div>
          </>
        )}

        {state.is_player && (
          <div className="cards">
            {state.your_cards.map((c: number) => (
              <button
                key={c}
                className={`card ${selected.includes(c) ? "selected" : ""}`}
                onClick={() => toggle(c)}
              >
                {cardName(c)}
              </button>
            ))}
          </div>
        )}
      </div>
    </div>
  );
}
