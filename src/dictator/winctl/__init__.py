"""winctl: the agent's hands on the Windows PC (study 07 §3, §5; study 06 §2.2).

`install(harness)` registers the `mac` and `macmcp` tool services and puts a `WinCtl` object at
`harness.components["winctl"]` for the app and CLIs (permissions, MCP servers, keep-awake, login item, toasts).
"""
from __future__ import annotations

import sys
from dataclasses import dataclass, field
from typing import TYPE_CHECKING, Any

from . import l10n, login, toast
from .backends import WindowsScriptBackend
from .desktop import AppGate, DesktopControl
from .files import FileGate
from .keepawake import KeepAwake
from .mcp_servers import MCPServers
from .policy import FILE_NAME, PermissionStore, WindowsPermissions
from .powershell import PowerShellTool
from .scripts import ScriptBroker
from .services import MacMCPService, MacService

if TYPE_CHECKING:
    from ..core.harness import Harness

__all__ = ["WinCtl", "install"]


@dataclass
class WinCtl:
    """What the app/CLI areas use (harness.components["winctl"])."""
    permissions: PermissionStore
    files: FileGate
    servers: MCPServers
    keep_awake: KeepAwake
    desktop: DesktopControl
    mac: MacService
    macmcp: MacMCPService
    login: Any = login
    toast: Any = toast
    extra: dict[str, Any] = field(default_factory=dict)

    def load_permissions(self) -> WindowsPermissions:
        return self.permissions.load()

    def forget_app_approvals(self) -> None:
        """Settings → Windows: "Forget apps the agent may use this session"."""
        if isinstance(self.desktop.gate, AppGate):
            self.desktop.gate.forget()


class _UnavailableDriver:
    """Desktop control off Windows (tests on other platforms, CI)."""

    def target(self, command: str, parsed: Any) -> None:
        from .desktop import DesktopError
        raise DesktopError("desktop control needs Windows")

    def run(self, command: str, parsed: Any, stdin: str | None) -> dict[str, Any]:
        from .desktop import DesktopError
        raise DesktopError("desktop control needs Windows")

    def running(self, exe: str) -> bool:
        return False

    async def submit(self, fn: Any) -> Any:
        return fn()

    def close(self) -> None:
        pass


def install(harness: Harness) -> WinCtl:
    l10n.set_language_source(lambda: harness.config.language)
    log = lambda message: harness.log("windows", message)
    confirm = harness.approvals.confirm
    store = PermissionStore(harness.paths.state_file(FILE_NAME))
    gate = FileGate(dictator_home=str(harness.paths.home), data_drives=lambda: store.load().data_drives)

    broker = ScriptBroker(permissions=store.load, backend=WindowsScriptBackend(confirm), confirm=confirm, log=log)
    powershell = PowerShellTool(permissions=store.load, confirm=confirm, log=log)
    if sys.platform == "win32":
        from .uia import UIADriver
        driver: Any = UIADriver()
    else:
        driver = _UnavailableDriver()
    desktop = DesktopControl(driver=driver, permissions=store.load, confirm=confirm, log=log, remember=gate.remember)
    servers = MCPServers(harness.paths.state_file("mcp.json"), confirm=confirm, secret=harness.secrets.get, log=log,
                         remember=gate.remember, remembered_forget=harness.approvals.remembered.forget)
    mac = MacService(broker=broker, powershell=powershell, desktop=desktop, files=gate, confirm=confirm, log=log)
    macmcp = MacMCPService(servers=servers, files=gate, confirm=confirm, log=log)
    harness.register_service(mac)
    harness.register_service(macmcp)

    keep_awake = KeepAwake(reason=lambda: l10n.tr("keepawake.reason"), log=log)
    winctl = WinCtl(permissions=store, files=gate, servers=servers, keep_awake=keep_awake, desktop=desktop, mac=mac,
                    macmcp=macmcp)
    harness.components["winctl"] = winctl

    from . import chrome

    class _Chrome:
        """harness.components["chrome"]: the user's Chrome as an MCP server (see winctl/chrome.py)."""

        installed = staticmethod(chrome.chrome_installed)
        node = staticmethod(chrome.node_installed)

        def config(self):
            return servers.find(chrome.CHROME_ID)

        def enabled(self) -> bool:
            server = servers.find(chrome.CHROME_ID)
            return bool(server and server.enabled)

        def enable(self, on: bool = True):
            return chrome.enable(servers, on)

        async def enable_by_agent(self, chat=None):
            return await chrome.enable_by_agent(servers, chat)

        async def check(self) -> int:
            server = servers.find(chrome.CHROME_ID)
            if server is None:
                raise ValueError("Chrome is off")
            return len(await servers.tools(server))

    harness.components["chrome"] = _Chrome()

    async def startup() -> None:
        if sys.platform == "win32":
            try:
                if not toast.aumid_registered():
                    toast.register_aumid()
            except OSError as e:
                log(f"toast app id: {e}")
        if harness.config.keepAwake:
            keep_awake.start()

    async def shutdown() -> None:
        keep_awake.stop()
        await servers.stop_all()
        driver.close()

    harness.on_startup(startup)
    harness.on_shutdown(shutdown)
    return winctl
