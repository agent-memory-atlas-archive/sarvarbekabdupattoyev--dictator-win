"""Service `memory` (port of MemoryTools.swift; timeout 220)."""
from __future__ import annotations

from typing import Any

from ..contracts import ToolContext
from ..memory import KINDS, DeepMemoryError
from .kit import Service, ToolFailure, int_arg, need_int, text_arg, tool

KIND = {"type": "string", "enum": list(KINDS),
        "description": "profile (who they are), preference, person (someone in their life), project, routine (habits "
                       "and patterns), fact."}


class MemoryService(Service):
    name = "memory"
    timeout = 220
    instructions = ("Long-term memory about the user, kept on their PC and shared by every chat, custom agent, "
                    "background task and automation. Save small durable details the moment you learn them (names, "
                    "family and colleagues, preferences, routines, projects, how they like answers) and recall before "
                    "answering when the past may matter; recall also returns what deep memory learned on its own from "
                    "conversations (\"learned\": events with dates, people, routines, patterns). One fact per memory. "
                    "The memory is linked like notes: write people, places, projects and other names that come up "
                    "again as [[Name]] (the same spelling every time), so memories about them connect; recall then "
                    "also returns memories linked to what it found, and memory_page opens everything about one name. "
                    "Never store passwords, codes, keys, card or account numbers.")
    unavailable = "memory is not available in this mode"
    TOOLS = [
        tool("remember", "Save one durable detail about the user so every chat and agent knows it from now on. A "
             "similar memory is updated instead of duplicated.",
             {"text": {"type": "string", "description": "One short fact in the third person, with names that come "
                       "up again as [[links]], e.g. \"Prefers answers in Russian\" or \"[[Anna]] is their sister, "
                       "lives in [[Berlin]]\"."}, "kind": KIND}, ["text"]),
        tool("recall", "Search the memory for what you know about a person, project or topic, by meaning as well as "
             "words, and past conversations with the user in any chat about it (\"what did we decide about the "
             "trip?\").",
             {"query": {"type": "string", "description": "A question or words to look for, in any language; empty "
                        "returns the most recent memories."},
              "limit": {"type": "integer", "minimum": 1, "maximum": 50}}),
        tool("update_memory", "Correct a memory that changed.",
             {"id": {"type": "integer"}, "text": {"type": "string"}, "kind": KIND}, ["id"]),
        tool("forget", "Delete a memory that is wrong or that the user asked you to forget.",
             {"id": {"type": "integer"}}, ["id"]),
        tool("list_memory", "Everything in the memory, optionally of one kind, for when the user asks what you know "
             "about them.", {"kind": KIND}),
        tool("review_memory", "Review recent conversations now and update the memory, instead of waiting for the "
             "daily review."),
        tool("memory_page", "Open the memory's page about one person, place, project or topic: the memories that "
             "link it as [[name]], those that only mention it, the names that come up with it, and what deep memory "
             "learned about it.",
             {"name": {"type": "string", "description": "The name, as in [[name]] (\"Anna\", \"Dictator\")."}},
             ["name"]),
        tool("reflect_memory", "Think over everything remembered about the user, including past conversations, to "
             "answer a question that needs reasoning across it (\"what do I usually do on Mondays?\", \"how has my "
             "plan for the trip changed?\"). Slower than recall; use recall for simple lookups.",
             {"question": {"type": "string"}}, ["question"]),
    ]

    @property
    def memory(self) -> Any:
        manager = self.h.components.get("memory")
        if manager is None:
            raise ToolFailure(self.unavailable)
        return manager

    def available(self) -> bool:
        return self.h.components.get("memory") is not None

    def _source(self, args: dict[str, Any], ctx: ToolContext) -> str:
        explicit = args.get("_source")
        if isinstance(explicit, str) and explicit.strip():
            return explicit.strip()
        if ctx.agent:
            hub = self.h.components.get("automation")
            agent = hub.agents.find(ctx.agent) if hub else None
            if agent is not None:
                return f"agent {agent.name}"
        return ctx.source or "chat"

    async def t_remember(self, args: dict[str, Any], ctx: ToolContext) -> Any:
        kind = text_arg(args, "kind") or "fact"
        item = self.memory.remember(text_arg(args, "text"), kind if kind in KINDS else "fact", self._source(args, ctx))
        return {"memory": item.json(), "message": "Saved. Every chat and agent knows this now."}

    async def t_recall(self, args: dict[str, Any], ctx: ToolContext) -> Any:
        manager = self.memory
        limit = min(max(int_arg(args, "limit") or 10, 1), 50)
        query = text_arg(args, "query")
        scored = await manager.store.search_scored(query, limit)
        conversations = [{"chat": t.chat, "date": t.date, "user": t.user[:800], "you": t.reply[:800]}
                         for t in await manager.store.search_conversations(query, 3)]
        meaning = manager.index.enabled and not manager.index.cooling_down
        memories = []
        for item, relevance in scored:
            entry = item.json()
            if relevance is not None:
                entry["relevance"] = round(relevance, 2)
            memories.append(entry)
        result: dict[str, Any] = {"memories": memories, "count": len(memories), "conversations": conversations,
                                  "search": "meaning and words" if meaning else "words only"}
        if query and memories:
            linked = manager.linked([m["id"] for m in memories[:5]], 5)
            if linked:
                result["linked"] = linked          # one step along the [[links]] from what was found
        if not meaning:
            result["search_note"] = ("Saved memories are matched by their words here: meaning search over them needs "
                                     "an embeddings model, which the current model provider doesn't offer. Deep "
                                     "memory (learned) searches by meaning when it answers.")
        deep = manager.deep
        if deep.active and query:
            until = deep.recall_paused_until
            if until is not None:
                import datetime as dt
                result["learned_error"] = ("deep memory is paused after several slow answers; it is tried again from "
                                           + dt.datetime.fromtimestamp(until, dt.UTC).isoformat())
            else:
                try:
                    found = await deep.tool_recall(query, min(limit, 20) * 120)
                    result["learned"] = [f.json() for f in found[:limit]]
                except DeepMemoryError as e:
                    result["learned_error"] = str(e)
                    pending = await deep.pending_operations()
                    if pending is None:
                        result["learned_status"] = ("deep memory didn't report its queue either; it may be "
                                                    "restarting or overloaded")
                    elif pending > 0:
                        plus = "+" if pending >= 100 else ""
                        result["learned_status"] = (f"deep memory is still learning {pending}{plus} queued item"
                                                    f"{'' if pending == 1 else 's'} from chats, which slows recall "
                                                    "until it catches up")
                    else:
                        result["learned_status"] = "deep memory is running with nothing queued, so it is just slow now"
        return result

    async def t_update_memory(self, args: dict[str, Any], ctx: ToolContext) -> Any:
        kind = text_arg(args, "kind") or None
        text = args.get("text") if isinstance(args.get("text"), str) else None
        item = self.memory.update(need_int(args), text, kind)
        return {"memory": item.json()}

    async def t_forget(self, args: dict[str, Any], ctx: ToolContext) -> Any:
        item_id = need_int(args)
        if not self.memory.forget(item_id):
            raise ToolFailure(f"no memory #{item_id}")
        return {"forgotten": item_id}

    async def t_list_memory(self, args: dict[str, Any], ctx: ToolContext) -> Any:
        kind = text_arg(args, "kind") or None
        items = self.memory.list(kind if kind in KINDS else None)
        return {"memories": items, "count": len(items)}

    async def t_review_memory(self, args: dict[str, Any], ctx: ToolContext) -> Any:
        return {"changes": await self.memory.review(force=True)}

    async def t_memory_page(self, args: dict[str, Any], ctx: ToolContext) -> Any:
        name = text_arg(args, "name").strip().strip("[]").strip()
        if not name:
            raise ToolFailure("name is required")
        view = await self.memory.page(name)
        if view is None:
            raise ToolFailure(f"no memory links or mentions {name!r}; try recall, or remember something about it "
                              f"with [[{name}]]")
        return view

    async def t_reflect_memory(self, args: dict[str, Any], ctx: ToolContext) -> Any:
        question = text_arg(args, "question")
        if not question:
            raise ToolFailure("question is required")
        deep = self.memory.deep
        if not deep.active:
            raise ToolFailure("deep memory is off, so reflect_memory can't run; use recall instead")
        try:
            answer = await deep.reflect(question)
        except DeepMemoryError as e:
            raise ToolFailure(str(e)) from e
        return {"answer": answer, "note": "Built from what deep memory learned; it may be incomplete or out of date."}
