"""Helpers for detecting a running Minecraft Java client process."""
from __future__ import annotations

import os
from typing import Iterable


_JAVA_PROCESS_NAMES = frozenset({"java", "java.exe", "javaw", "javaw.exe"})
_CLIENT_MAIN_MARKERS = (
    "net.minecraft.client.main.main",
    "net.minecraft.client.main.mainclient",
)
_CLIENT_ARGUMENTS = frozenset({
    "--username", "--uuid", "--accesstoken", "--clientid", "--xuid",
})


def is_minecraft_client_process(process_name: str, command_line: Iterable[str] | None) -> bool:
    """Return True only for Java commands that look like a Minecraft *client*.

    Server JVMs are deliberately excluded: they normally do not carry the
    launcher-generated ``--gameDir`` + player identity arguments.
    """
    name = str(process_name or "").replace("\\", "/").rsplit("/", 1)[-1].casefold()
    if name not in _JAVA_PROCESS_NAMES:
        return False

    try:
        args = [str(value) for value in (command_line or ()) if value is not None]
    except (TypeError, ValueError):
        return False
    if not args:
        return False

    folded = [arg.casefold() for arg in args]
    joined = " ".join(folded)
    if any(marker in joined for marker in _CLIENT_MAIN_MARKERS):
        return True

    # Vanilla and modern loader launches have a game directory and user token.
    has_game_dir = any(arg in {"--gamedir", "--gamedirectory"} or
                       arg.startswith(("--gamedir=", "--gamedirectory=")) for arg in folded)
    has_player_identity = any(arg in _CLIENT_ARGUMENTS or
                              any(arg.startswith(flag + "=") for flag in _CLIENT_ARGUMENTS)
                              for arg in folded)
    if has_game_dir and has_player_identity:
        return True

    # Forge/NeoForge/Fabric launchers can use a loader bootstrap main class.
    # Only accept it when the arguments also identify a client launch target.
    has_client_target = any(
        ("client" in folded[index + 1] if index + 1 < len(folded) else False)
        for index, value in enumerate(folded) if value == "--launchtarget"
    ) or any(value.startswith("--launchtarget=") and "client" in value for value in folded)
    has_loader_bootstrap = any(
        marker in joined for marker in (
            "cpw.mods.bootstraplauncher.bootstraplauncher",
            "net.fabricmc.loader.impl.launch.knot.knotclient",
            "org.quiltmc.loader.impl.launch.knot.knotclient",
        )
    )
    return has_loader_bootstrap and (has_client_target or has_game_dir)
