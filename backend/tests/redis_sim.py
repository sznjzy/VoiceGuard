import asyncio
from dataclasses import dataclass, field
import time
from typing import Any

from redis.exceptions import ResponseError


@dataclass
class PendingEntry:
    message_id: str
    consumer: str
    delivered_at_ms: float
    delivery_count: int = 1


@dataclass
class StreamState:
    entries: list[tuple[str, dict[str, Any]]] = field(default_factory=list)
    seq: int = 0
    groups: dict[str, dict[str, Any]] = field(default_factory=dict)


class InMemoryRedisStreams:
    """Faithful in-memory Redis Streams + Consumer Group + PEL simulator for tests."""

    def __init__(self) -> None:
        self.streams: dict[str, StreamState] = {}
        self.healthy: bool = True
        self.fail_xadd: bool = False
        self.fail_xreadgroup: bool = False
        self._clock_offset_ms: float = 0.0

    def advance_time_ms(self, ms: float) -> None:
        self._clock_offset_ms += ms

    def _now_ms(self) -> float:
        return (time.monotonic() * 1000.0) + self._clock_offset_ms

    async def ping(self) -> bool:
        if not self.healthy:
            raise ConnectionError("Redis unavailable")
        return True

    async def aclose(self) -> None:
        return None

    async def xadd(
        self,
        name: str,
        fields: dict[str, Any],
        maxlen: int | None = None,
        approximate: bool = True,
    ) -> str:
        if not self.healthy or self.fail_xadd:
            raise ConnectionError("Redis unavailable during XADD")
        st = self.streams.setdefault(name, StreamState())
        st.seq += 1
        msg_id = f"{int(self._now_ms())}-{st.seq}"
        st.entries.append((msg_id, dict(fields)))
        if maxlen is not None and len(st.entries) > maxlen:
            st.entries = st.entries[-maxlen:]
        return msg_id

    async def xlen(self, name: str) -> int:
        if not self.healthy:
            raise ConnectionError("Redis unavailable")
        st = self.streams.get(name)
        return len(st.entries) if st else 0

    async def xgroup_create(
        self, name: str, groupname: str, id: str = "0", mkstream: bool = False
    ) -> bool:
        if not self.healthy:
            raise ConnectionError("Redis unavailable")
        if name not in self.streams:
            if not mkstream:
                raise ResponseError("ERR The XGROUP subcommand requires the key to exist")
            self.streams[name] = StreamState()
        st = self.streams[name]
        if groupname in st.groups:
            raise ResponseError("BUSYGROUP Consumer Group name already exists")
        st.groups[groupname] = {
            "last_index": 0 if id == "0" else len(st.entries),
            "pel": {},  # msg_id -> PendingEntry
        }
        return True

    async def xpending(self, name: str, groupname: str) -> dict[str, Any]:
        if not self.healthy:
            raise ConnectionError("Redis unavailable")
        st = self.streams.get(name)
        if not st or groupname not in st.groups:
            return {"pending": 0}
        return {"pending": len(st.groups[groupname]["pel"])}

    async def xreadgroup(
        self,
        groupname: str,
        consumername: str,
        streams: dict[str, str],
        count: int | None = None,
        block: int | None = None,
    ) -> list[tuple[str, list[tuple[str, dict[str, Any]]]]]:
        if not self.healthy or self.fail_xreadgroup:
            raise ConnectionError("Redis unavailable during XREADGROUP")
        results = []
        now = self._now_ms()
        for stream_name, cursor in streams.items():
            st = self.streams.get(stream_name)
            if not st or groupname not in st.groups:
                continue
            grp = st.groups[groupname]
            if cursor == ">":
                start = grp["last_index"]
                end = len(st.entries) if count is None else min(len(st.entries), start + count)
                batch = st.entries[start:end]
                grp["last_index"] = end
                for msg_id, _fields in batch:
                    grp["pel"][msg_id] = PendingEntry(
                        message_id=msg_id,
                        consumer=consumername,
                        delivered_at_ms=now,
                        delivery_count=1,
                    )
                if batch:
                    results.append((stream_name, list(batch)))
        if not results and block:
            await asyncio.sleep(min(block / 1000.0, 0.02))
        return results

    async def xautoclaim(
        self,
        name: str,
        groupname: str,
        consumername: str,
        min_idle_time: int,
        start_id: str = "0-0",
        count: int | None = None,
    ) -> tuple[str, list[tuple[str, dict[str, Any]]], list[str]]:
        if not self.healthy:
            raise ConnectionError("Redis unavailable during XAUTOCLAIM")
        st = self.streams.get(name)
        if not st or groupname not in st.groups:
            return ("0-0", [], [])
        grp = st.groups[groupname]
        now = self._now_ms()
        entry_map = {mid: fields for mid, fields in st.entries}
        claimed: list[tuple[str, dict[str, Any]]] = []
        for mid, pending in list(grp["pel"].items()):
            if count is not None and len(claimed) >= count:
                break
            if (now - pending.delivered_at_ms) >= min_idle_time:
                pending.consumer = consumername
                pending.delivered_at_ms = now
                pending.delivery_count += 1
                if mid in entry_map:
                    claimed.append((mid, entry_map[mid]))
        return ("0-0", claimed, [])

    async def xack(self, name: str, groupname: str, *ids: str) -> int:
        if not self.healthy:
            raise ConnectionError("Redis unavailable during XACK")
        st = self.streams.get(name)
        if not st or groupname not in st.groups:
            return 0
        pel = st.groups[groupname]["pel"]
        acked = 0
        for mid in ids:
            if mid in pel:
                del pel[mid]
                acked += 1
        return acked
