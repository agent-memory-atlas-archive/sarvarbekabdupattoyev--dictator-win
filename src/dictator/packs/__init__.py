"""Skill packs: skills, agent roles, commands, coding rules and guard hooks from GitHub repositories, for the agent.

The built-in pack is ECC (github.com/affaan-m/ECC, MIT, pinned to one commit); the user can add other skill
repositories. A pack is downloaded on first use, indexed and scanned (shield.py); nothing reaches the agent until
an item is turned on. Items that are on become Hermes skills under HERMES_HOME/skills/<pack>/ and ECC's guard hooks
become Hermes shell hooks (native mode). The audit checks the agent's whole setup the same way.

`install(harness)` registers the component `packs` (PackManager), the tool service `packs` (PacksService) and the
/skills chat command. The native runtime applies the packs at boot and through `refresh_addons()`.
"""
from __future__ import annotations

from typing import Any

from .commands import handle_command
from .manager import PackError, PackManager
from .service import PacksService

__all__ = ["PackError", "PackManager", "PacksService", "handle_command", "install"]


def install(harness: Any) -> PackManager:
    manager = PackManager(harness)
    harness.components["packs"] = manager
    harness.register_service(PacksService(harness, manager))
    if handle_command not in harness.command_handlers:
        harness.command_handlers.insert(0, handle_command)
    return manager
