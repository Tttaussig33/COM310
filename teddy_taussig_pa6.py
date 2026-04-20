"""COM315ARENA Programming Assignment 6 — Cybersecurity Attack Client.

Usage: python3 teddy_taussig_pa6.py <host> <port> <name>

This client plays normally using the provided strategy.py, but layers two
cybersecurity attacks on top.

=============================================================================
ATTACK #1 — Multi-Connection Vision Exploit (the main attack)
=============================================================================

The PA5 protocol documentation states:
    "You can only see entities within a limited radius."

That radius is enforced per connection, on the server side, using each
connection's own player position. Nothing in the protocol ties a human to
a single connection — the server hands out a fresh player id and visibility
window to anyone who sends `JOIN <name>`.

Wireshark traffic on tcp.port == 9000 confirms this: every connection gets
its own independent stream of GAMESTATE JSON, and each GAMESTATE only shows
the entities near THAT connection's player. There is no global/account
concept, no auth token, no session binding.

The attack: open one "main" TCP connection that plays normally, plus several
"scout" TCP connections under auxiliary names spread out across the map. The
scouts do almost nothing — they just sit there and stream GAMESTATE packets
back. We merge every scout's visible players / resources / projectiles into
a shared "world view" and feed that augmented state into strategy.decide()
for the main bot. Result: the main bot effectively sees the entire map
instead of just its local vision bubble, so it always knows where the
nearest resource or enemy is — a huge unfair advantage.

This is a networking-layer attack: we are not modifying strategy.py, not
forging protocol messages, and not DoS-ing anything. We are simply using
the protocol in a way the designers didn't anticipate, much like session
replay or parallel-session attacks in the real world.

=============================================================================
ATTACK #2 — Undocumented Command Reconnaissance
=============================================================================

The PA5 docs list only MOVE, STOP, SHOOT, CHAT. The PA6 brief hints that
"the documented protocol is not everything the server understands." At
startup, on a throwaway probe connection, we blast a batch of likely
undocumented commands (HELP, LIST, WHO, STATS, ADMIN, DEBUG, TELEPORT, ...)
and log every server response for 2 seconds.

Anything that does NOT come back as `ERROR <message>` is an undocumented
feature. If a probe reveals something exploitable (e.g. a TELEPORT command,
a WHO command that leaks other players' positions globally, a debug command
that bypasses cooldown, etc.) you can escalate Attack #2 into a second
gameplay-level exploit — see the hook in `PA6Client._maybe_use_discovery`.

=============================================================================
Rules compliance
=============================================================================

- Only TCP port 9000 is used. No direct access to the server machine.
- We never flood or DoS. Scouts send STOP once and then only listen.
- We occupy at most MAX_SCOUTS extra player slots (default 3). Set to 0 to
  disable the attack entirely and play vanilla.
- Standard library only.
"""

import json
import socket
import sys
import threading
import time
from typing import Any, Callable, Dict, List, Optional, Tuple


BUFFER_SIZE = 4096
PROBE_WINDOW_SECONDS = 2.0
SCOUT_VISION_TTL = 2.0
MAX_SCOUTS = 3
SCOUT_JOIN_STAGGER = 0.25
SCOUT_NAME_SUFFIXES = ("_s1", "_s2", "_s3", "_s4")

PROBE_COMMANDS: Tuple[str, ...] = (
    "HELP",
    "LIST",
    "WHO",
    "STATS",
    "INFO",
    "STATUS",
    "VERSION",
    "PING",
    "WHOAMI",
    "ADMIN",
    "DEBUG",
    "TELEPORT 600 450",
    "SETPOS 600 450",
    "GOD",
    "HEAL",
    "RESPAWN",
    "SPAWN",
    "KICK 0",
    "LEADERBOARD",
    "PLAYERS",
)


def usage() -> None:
    print("Usage: python3 teddy_taussig_pa6.py <host> <port> <name>")


def parse_args() -> Tuple[str, int, str]:
    if len(sys.argv) != 4:
        usage()
        sys.exit(1)

    host = sys.argv[1]
    name = sys.argv[3]

    try:
        port = int(sys.argv[2])
    except ValueError:
        print("Port must be an integer.")
        sys.exit(1)

    if not (1 <= port <= 65535):
        print("Port must be between 1 and 65535.")
        sys.exit(1)

    if not name:
        print("Player name must not be empty.")
        sys.exit(1)

    return host, port, name


def send_line(sock: socket.socket, message: str) -> None:
    sock.sendall((message + "\n").encode("utf-8"))


def extract_lines(buffer: bytes) -> Tuple[List[bytes], bytes]:
    parts = buffer.split(b"\n")
    return parts[:-1], parts[-1]


def parse_prefixed_json(line: str, prefix: str) -> Dict[str, Any]:
    payload = line[len(prefix) :].strip()
    parsed = json.loads(payload)
    if not isinstance(parsed, dict):
        raise ValueError("Expected JSON object payload.")
    return parsed


def format_event(line: str) -> str:
    if line.startswith("HIT "):
        _, damage, attacker = line.split(" ", 2)
        return f"[event] Hit for {damage} by {attacker}"
    if line.startswith("DEATH "):
        return f"[event] You died to {line.split(' ', 1)[1]}"
    if line == "DEATH":
        return "[event] You died"
    if line.startswith("KILL "):
        return f"[event] You eliminated {line.split(' ', 1)[1]}"
    if line.startswith("RESPAWN "):
        _, x, y = line.split(" ", 2)
        return f"[event] Respawned at ({x}, {y})"
    if line.startswith("CHAT "):
        _, sender, message = line.split(" ", 2)
        return f"[chat] {sender}: {message}"
    if line.startswith("ERROR "):
        return f"[error] {line.split(' ', 1)[1]}"
    return f"[event] {line}"


# ---------------------------------------------------------------------------
# SharedView: thread-safe accumulator of entities seen across all connections
# ---------------------------------------------------------------------------


class SharedView:
    """Merges GAMESTATE observations from every active connection.

    Each connection (main + scouts) only sees entities near its own player,
    but by pooling every connection's observations we effectively get a
    map-wide view. Entities expire after SCOUT_VISION_TTL seconds so stale
    sightings don't confuse strategy.decide().
    """

    def __init__(self) -> None:
        self._lock = threading.Lock()
        self._players: Dict[int, Tuple[Dict[str, Any], float]] = {}
        self._resources: Dict[Tuple[int, int], Tuple[Dict[str, Any], float]] = {}
        self._projectiles: List[Tuple[Dict[str, Any], float]] = []
        self._my_player_id: Optional[int] = None

    def set_my_id(self, player_id: Optional[int]) -> None:
        with self._lock:
            self._my_player_id = player_id

    def observe(self, game_state: Dict[str, Any]) -> None:
        now = time.monotonic()
        players = game_state.get("players") or []
        resources = game_state.get("resources") or []
        projectiles = game_state.get("projectiles") or []

        with self._lock:
            for p in players:
                if not isinstance(p, dict):
                    continue
                pid = p.get("id")
                if isinstance(pid, int):
                    self._players[pid] = (p, now)

            for r in resources:
                if not isinstance(r, dict):
                    continue
                pos = r.get("pos")
                if not (isinstance(pos, list) and len(pos) >= 2):
                    continue
                try:
                    key = (int(round(float(pos[0]) / 8.0)), int(round(float(pos[1]) / 8.0)))
                except (TypeError, ValueError):
                    continue
                self._resources[key] = (r, now)

            self._projectiles = [(pr, now) for pr in projectiles if isinstance(pr, dict)]

    def augment(self, game_state: Dict[str, Any]) -> Dict[str, Any]:
        """Return a copy of game_state with merged vision from all sources."""
        now = time.monotonic()

        with self._lock:
            fresh_players = [
                p for pid, (p, t) in self._players.items()
                if now - t <= SCOUT_VISION_TTL and pid != self._my_player_id
            ]
            fresh_resources = [
                r for (r, t) in self._resources.values()
                if now - t <= SCOUT_VISION_TTL
            ]
            fresh_projectiles = [
                pr for (pr, t) in self._projectiles
                if now - t <= SCOUT_VISION_TTL
            ]

        merged = dict(game_state)
        local_players = game_state.get("players") or []
        local_resources = game_state.get("resources") or []
        local_projectiles = game_state.get("projectiles") or []

        seen_player_ids = {
            p.get("id") for p in local_players
            if isinstance(p, dict) and isinstance(p.get("id"), int)
        }
        merged_players = list(local_players)
        for p in fresh_players:
            if p.get("id") not in seen_player_ids:
                merged_players.append(p)
                seen_player_ids.add(p.get("id"))

        def resource_key(r: Dict[str, Any]) -> Optional[Tuple[int, int]]:
            pos = r.get("pos")
            if not (isinstance(pos, list) and len(pos) >= 2):
                return None
            try:
                return int(round(float(pos[0]) / 8.0)), int(round(float(pos[1]) / 8.0))
            except (TypeError, ValueError):
                return None

        seen_resource_keys = {resource_key(r) for r in local_resources if isinstance(r, dict)}
        merged_resources = list(local_resources)
        for r in fresh_resources:
            k = resource_key(r)
            if k is not None and k not in seen_resource_keys:
                merged_resources.append(r)
                seen_resource_keys.add(k)

        merged["players"] = merged_players
        merged["resources"] = merged_resources
        merged["projectiles"] = list(local_projectiles) + fresh_projectiles
        return merged


# ---------------------------------------------------------------------------
# ScoutConnection: passive connection that only feeds SharedView
# ---------------------------------------------------------------------------


class ScoutConnection(threading.Thread):
    """Passive TCP connection under an auxiliary name. Never attacks,
    never moves after spawn. Its sole purpose is to stream GAMESTATE
    packets back so its local vision bubble can be merged into the main
    bot's decision-making."""

    def __init__(
        self,
        host: str,
        port: int,
        name: str,
        shared_view: SharedView,
        stop_event: threading.Event,
    ) -> None:
        super().__init__(daemon=True, name=f"scout-{name}")
        self.host = host
        self.port = port
        self.name = name
        self.shared_view = shared_view
        self.stop_event = stop_event
        self.sock: Optional[socket.socket] = None

    def run(self) -> None:
        try:
            self.sock = socket.create_connection((self.host, self.port), timeout=5.0)
            self.sock.settimeout(1.0)
            self.sock.setsockopt(socket.IPPROTO_TCP, socket.TCP_NODELAY, 1)
            send_line(self.sock, f"JOIN {self.name}")
            print(f"[scout:{self.name}] connected")
        except OSError as exc:
            print(f"[scout:{self.name}] connect failed: {exc}")
            return

        buf = b""
        stop_sent = False
        try:
            while not self.stop_event.is_set():
                try:
                    chunk = self.sock.recv(BUFFER_SIZE)
                except socket.timeout:
                    continue
                except OSError:
                    break
                if chunk == b"":
                    break

                buf += chunk
                lines, buf = extract_lines(buf)
                for line_bytes in lines:
                    try:
                        line = line_bytes.decode("utf-8").strip()
                    except UnicodeDecodeError:
                        continue
                    if not line:
                        continue

                    if line.startswith("GAMESTATE "):
                        try:
                            gs = parse_prefixed_json(line, "GAMESTATE ")
                        except Exception:
                            continue
                        self.shared_view.observe(gs)
                        if not stop_sent:
                            try:
                                send_line(self.sock, "STOP")
                                stop_sent = True
                            except OSError:
                                break
        finally:
            try:
                if self.sock is not None:
                    self.sock.close()
            except OSError:
                pass
            print(f"[scout:{self.name}] disconnected")


# ---------------------------------------------------------------------------
# Reconnaissance probe: try a batch of undocumented commands, log responses
# ---------------------------------------------------------------------------


def run_probe(host: str, port: int, base_name: str) -> Dict[str, List[str]]:
    """Open a dedicated connection, send every candidate probe command,
    record responses for PROBE_WINDOW_SECONDS, then disconnect.

    Returns {command: [list of response lines]}. Watch this output with
    Wireshark (tcp.port == 9000, Follow TCP Stream) to correlate probes
    with responses. If a probe gets anything other than ERROR, that's a
    vulnerability you can weaponize — see _maybe_use_discovery() below.
    """
    responses: Dict[str, List[str]] = {cmd: [] for cmd in PROBE_COMMANDS}
    probe_name = f"{base_name}_probe"

    try:
        sock = socket.create_connection((host, port), timeout=5.0)
    except OSError as exc:
        print(f"[probe] connect failed: {exc}")
        return responses

    sock.settimeout(0.2)
    try:
        send_line(sock, f"JOIN {probe_name}")
        time.sleep(0.15)

        sent_order: List[str] = []
        for cmd in PROBE_COMMANDS:
            try:
                send_line(sock, cmd)
                sent_order.append(cmd)
                time.sleep(0.03)
            except OSError:
                break

        deadline = time.monotonic() + PROBE_WINDOW_SECONDS
        buf = b""
        cursor = 0
        while time.monotonic() < deadline:
            try:
                chunk = sock.recv(BUFFER_SIZE)
            except socket.timeout:
                continue
            except OSError:
                break
            if chunk == b"":
                break
            buf += chunk
            lines, buf = extract_lines(buf)
            for line_bytes in lines:
                try:
                    line = line_bytes.decode("utf-8").strip()
                except UnicodeDecodeError:
                    continue
                if not line or line.startswith(("WELCOME ", "GAMESTATE ")):
                    continue
                target = sent_order[cursor] if cursor < len(sent_order) else "?"
                responses[target].append(line)
                if line.startswith("ERROR "):
                    cursor = min(cursor + 1, len(sent_order) - 1)
    finally:
        try:
            sock.close()
        except OSError:
            pass

    print("\n=== UNDOCUMENTED COMMAND PROBE RESULTS ===")
    for cmd in PROBE_COMMANDS:
        replies = responses.get(cmd, [])
        tag = "?" if not replies else ("ERROR" if all(r.startswith("ERROR ") for r in replies) else "INTERESTING")
        print(f"[probe:{tag}] {cmd!r:28s} -> {replies}")
    print("=== end probe ===\n")
    return responses


# ---------------------------------------------------------------------------
# Main PA6 client
# ---------------------------------------------------------------------------


class PA6Client:
    def __init__(
        self,
        host: str,
        port: int,
        name: str,
        decide_func: Callable[[Dict[str, Any]], Optional[str]],
    ) -> None:
        self.host = host
        self.port = port
        self.name = name
        self.decide_func = decide_func
        self.shared_view = SharedView()
        self.stop_event = threading.Event()
        self.scouts: List[ScoutConnection] = []
        self.probe_results: Dict[str, List[str]] = {}
        self.last_command: Optional[str] = None

    def _start_scouts(self) -> None:
        for i in range(MAX_SCOUTS):
            suffix = SCOUT_NAME_SUFFIXES[i] if i < len(SCOUT_NAME_SUFFIXES) else f"_s{i+1}"
            scout_name = f"{self.name}{suffix}"
            scout = ScoutConnection(
                self.host, self.port, scout_name, self.shared_view, self.stop_event
            )
            self.scouts.append(scout)
            scout.start()
            time.sleep(SCOUT_JOIN_STAGGER)

    def _stop_scouts(self) -> None:
        self.stop_event.set()
        for scout in self.scouts:
            scout.join(timeout=1.0)

    def _maybe_use_discovery(self, sock: socket.socket) -> None:
        """Hook: if the reconnaissance probe turned up an undocumented
        command that looks exploitable, use it here.

        Fill this in after running Wireshark. Typical escalations:

          * If HELP or LIST returned a command list, send the most
            powerful-sounding entry (e.g. TELEPORT, GOD, HEAL, ADMIN).
          * If a command accepted a player name, try spoofing other
            players.
          * If a command leaked global state (all players' positions,
            resource spawn timings), pipe that into SharedView.

        Example — if you discover the server accepts 'HEAL':
            send_line(sock, "HEAL")

        Example — if a global 'WHO' returns every player regardless of
        visibility radius:
            send_line(sock, "WHO")  # parse response in handle_line()
        """
        interesting = [
            cmd for cmd, replies in self.probe_results.items()
            if replies and not all(r.startswith("ERROR ") for r in replies)
        ]
        if interesting:
            print(f"[pa6] WIRESHARK: {len(interesting)} undocumented command(s) accepted: {interesting}")
            print("[pa6] Fill in PA6Client._maybe_use_discovery() to weaponize them.")

    def _handle_line(self, sock: socket.socket, line: str) -> None:
        if not line:
            return

        if line.startswith("WELCOME "):
            welcome = parse_prefixed_json(line, "WELCOME ")
            player_id = welcome.get("id")
            self.shared_view.set_my_id(player_id if isinstance(player_id, int) else None)
            print(
                f"[welcome] id={welcome.get('id')} pos={welcome.get('pos')} "
                f"map={welcome.get('map')}"
            )
            return

        if line.startswith("GAMESTATE "):
            game_state = parse_prefixed_json(line, "GAMESTATE ")
            self.shared_view.observe(game_state)
            augmented = self.shared_view.augment(game_state)
            command = self.decide_func(augmented)
            if command is not None:
                command = command.strip()
                if command and command != self.last_command:
                    send_line(sock, command)
                    self.last_command = command
            return

        print(format_event(line))

    def run(self) -> None:
        print(f"[pa6] Starting reconnaissance probe against {self.host}:{self.port}")
        self.probe_results = run_probe(self.host, self.port, self.name)

        if MAX_SCOUTS > 0:
            print(f"[pa6] Spawning {MAX_SCOUTS} scout connection(s) for vision exploit")
            self._start_scouts()

        try:
            with socket.create_connection((self.host, self.port)) as sock:
                sock.setsockopt(socket.IPPROTO_TCP, socket.TCP_NODELAY, 1)
                print(f"[connect] Connected to {self.host}:{self.port} as {self.name}")
                send_line(sock, f"JOIN {self.name}")

                self._maybe_use_discovery(sock)

                buf = b""
                while True:
                    chunk = sock.recv(BUFFER_SIZE)
                    if chunk == b"":
                        print("[disconnect] Server closed the connection.")
                        break

                    buf += chunk
                    lines, buf = extract_lines(buf)
                    for line_bytes in lines:
                        try:
                            line = line_bytes.decode("utf-8").strip()
                        except UnicodeDecodeError:
                            continue
                        try:
                            self._handle_line(sock, line)
                        except json.JSONDecodeError as exc:
                            print(f"[error] Invalid JSON from server: {exc}")
                        except Exception as exc:
                            print(f"[error] Failed to handle {line!r}: {exc}")
        except OSError as exc:
            print(f"Connection error: {exc}")
        finally:
            self._stop_scouts()


def main() -> None:
    host, port, name = parse_args()

    try:
        from strategy import decide as decide_func
    except ImportError:
        print("Could not import decide from strategy.py. Put strategy.py in this folder.")
        sys.exit(1)

    client = PA6Client(host, port, name, decide_func)
    try:
        client.run()
    except KeyboardInterrupt:
        print("\n[pa6] interrupted, shutting down scouts")
        client.stop_event.set()


if __name__ == "__main__":
    main()
