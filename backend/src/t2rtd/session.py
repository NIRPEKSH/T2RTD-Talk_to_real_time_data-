"""Short-lived conversation state in Redis.

Keys (all expire together after `session_ttl_s` of inactivity, refreshed on every turn):
  t2rtd:conv:{id}            hash  {actor, created_at}
  t2rtd:conv:{id}:turns      list  JSON turn records (structured context + full response),
                                   trimmed to the most recent `history_turns` for the planner
  t2rtd:conv:{id}:res:{rid}  string JSON result object (columns, rows, sql, executed_at)
  t2rtd:conv:{id}:lock       string per-conversation turn lock (serialises overlapping turns)

Conversation ids are server-generated (uuid4). A conversation belongs to the fixed local
demo actor; requests for an unknown or expired id get 404 and the client starts a new one.
"""

from __future__ import annotations

import asyncio
import json
import secrets
import uuid
from contextlib import asynccontextmanager
from datetime import UTC, datetime

import redis.asyncio as aioredis

PREFIX = "t2rtd:conv:"
MAX_STORED_TURNS = 50

_RELEASE_LUA = """
if redis.call('get', KEYS[1]) == ARGV[1] then return redis.call('del', KEYS[1]) else return 0 end
"""


class ConversationNotFound(Exception):
    pass


class ConversationBusy(Exception):
    pass


class SessionStore:
    def __init__(self, url: str, ttl_s: int, history_turns: int):
        self.r = aioredis.from_url(url, decode_responses=True)
        self.ttl = ttl_s
        self.history_turns = history_turns

    async def ping(self) -> bool:
        try:
            return bool(await self.r.ping())
        except Exception:
            return False

    async def close(self) -> None:
        await self.r.aclose()

    def _k(self, cid: str, suffix: str = "") -> str:
        return f"{PREFIX}{cid}{suffix}"

    async def create(self, actor: str) -> dict:
        cid = str(uuid.uuid4())
        now = datetime.now(UTC).isoformat(timespec="seconds")
        await self.r.hset(self._k(cid), mapping={"actor": actor, "created_at": now})
        await self.r.expire(self._k(cid), self.ttl)
        return {"conversation_id": cid, "created_at": now, "expires_in_s": self.ttl}

    async def get_meta(self, cid: str, actor: str) -> dict:
        meta = await self.r.hgetall(self._k(cid))
        if not meta or meta.get("actor") != actor:
            raise ConversationNotFound(cid)
        return meta

    async def touch(self, cid: str) -> None:
        keys = [self._k(cid), self._k(cid, ":turns")]
        async for k in self.r.scan_iter(match=self._k(cid, ":res:*"), count=100):
            keys.append(k)
        pipe = self.r.pipeline()
        for k in keys:
            pipe.expire(k, self.ttl)
        await pipe.execute()

    async def delete(self, cid: str) -> None:
        keys = [self._k(cid), self._k(cid, ":turns"), self._k(cid, ":lock")]
        async for k in self.r.scan_iter(match=self._k(cid, ":res:*"), count=100):
            keys.append(k)
        await self.r.delete(*keys)

    async def turns(self, cid: str) -> list[dict]:
        raw = await self.r.lrange(self._k(cid, ":turns"), 0, -1)
        return [json.loads(x) for x in raw]

    async def recent_context(self, cid: str) -> list[dict]:
        raw = await self.r.lrange(self._k(cid, ":turns"), -self.history_turns, -1)
        return [json.loads(x)["context"] for x in raw]

    async def append_turn(self, cid: str, record: dict) -> None:
        k = self._k(cid, ":turns")
        pipe = self.r.pipeline()
        pipe.rpush(k, json.dumps(record, default=str))
        pipe.ltrim(k, -MAX_STORED_TURNS, -1)
        pipe.expire(k, self.ttl)
        await pipe.execute()
        await self.touch(cid)

    async def save_result(self, cid: str, result: dict) -> str:
        rid = "r_" + secrets.token_hex(6)
        await self.r.set(self._k(cid, f":res:{rid}"), json.dumps(result, default=str), ex=self.ttl)
        return rid

    async def load_result(self, cid: str, rid: str) -> dict | None:
        if not rid or not rid.replace("_", "").isalnum():
            return None
        raw = await self.r.get(self._k(cid, f":res:{rid}"))
        return json.loads(raw) if raw else None

    @asynccontextmanager
    async def turn_lock(self, cid: str, wait_s: float, hold_s: int = 180):
        """Serialise turns within one conversation so a turn always sees the state left by
        the previous one (no stale-context races). Waits up to wait_s, then raises."""
        token = secrets.token_hex(8)
        key = self._k(cid, ":lock")
        deadline = asyncio.get_running_loop().time() + wait_s
        while not await self.r.set(key, token, nx=True, ex=hold_s):
            if asyncio.get_running_loop().time() >= deadline:
                raise ConversationBusy(cid)
            await asyncio.sleep(0.1)
        try:
            yield
        finally:
            await self.r.eval(_RELEASE_LUA, 1, key, token)
