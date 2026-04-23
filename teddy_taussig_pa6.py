"""COM315ARENA Programming Assignment 6 — Cybersecurity Attack Client

=============================================================================
ATTACK #1: Multi-connection vision
=============================================================================
    The PA5 protocol documentation states: "You can only see entities within
    a limited radius." That radius is enforced per connection on the server
    side using each connection's own player position. However, nothing in the
    protocol limits a human player to a single connection, the server will
    hand out a fresh player id and visibility window every time `JOIN <name>`
    is sent. Wireshark traffic on tcp.port == 9000 confirms this. On
    Wireshark we can see that every connection gets its own independent stream
    of GAMESTATE JSON, and each GAMESTATE shows the players near a single
    connection's player. There is no global/account concept, auth token, or
    session binding.
    To attack, we open one "main" TCP connection that plays normally, plus
    several "scout" TCP connections under different names spread out across
    the map. The scouts do almost nothing in terms of actually playing the
    game, they just sit there and stream GAMESTATE packets back which we
    merge together. Every scout's visible players and resources are combined
    into a shared "world view" and we feed that augmented state into
    strategy.decide() for the main bot. As a result the main bot effectively
    sees the entire map, or at least a lot more than before, instead of just
    its original local vision bubble. This way it has much better idea than it
    should of where the nearest resource or enemy is.
    This is a network layer attack that doesn't modify strategy.py, forge
    protocol messages, or DoS anything. It works around the fog-of-war
    limitation using a strategy similar to session replay and parallel
    session attacks.

=============================================================================
ATTACK #2: Roster information vulnerability
=============================================================================
    The PA5 docs list only MOVE, STOP, SHOOT, CHAT as inbound commands and
    only GAMESTATE, HIT, DEATH, KILL, RESPAWN, CHAT, ERROR as outbound
    messages. A Wireshark capture on tcp.port == 9000 reveals an additional
    outbound message type the docs don't mention:
    PLAYERS [{"id": 1, "name": "Teddy_2_probe", "score": 0,
                  "kills": 0, "alive": true}, ...]
    This is a broadcast the server sends to every connected client whenever
    the server roster changes (when a new player joins, someone dies, etc.).
    We took advantage of this information leakage because it gives the id,
    name, score, kill count, and life status of every player connected to the
    server, regardless of your visibility, building on our earlier vision
    enhancement. Our client listens for these broadcasts on every connection
    (main and scouts) and merges them. This is used to identify which players
    are our own scouts so our main bot doesn't target them, and to keep a
    list of all living players on the server.
    Additionally, we try 20 possible other command names at the start just to
    see if there are any undocumented commands that we might be able to guess
    and take advantage of.
"""

import json
import secrets
import socket
import sys
import threading
import time
from typing import Any, Callable, Dict, List, Optional, Tuple


BUFFER_SIZE = 4096
PROBE_PER_COMMAND_SECONDS = 0.25
PROBE_WARMUP_SECONDS = 3.0
SCOUT_VISION_TTL = 2.0
MAX_SCOUTS = 3
SCOUT_JOIN_STAGGER = 0.35
SCOUT_HEARTBEAT_SECONDS = 10.0
SESSION_SALT = secrets.token_hex(3)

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


def send_line(sock: socket.socket, message: str, tag: str = "send") -> None:
    sock.sendall((message + "\n").encode("utf-8"))
    print(f"[{tag}] {message}")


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
        self._friendly_ids: set = set()
        self._friendly_names: set = set()
        self._roster: Dict[int, Dict[str, Any]] = {}

    def set_my_id(self, player_id: Optional[int]) -> None:
        with self._lock:
            self._my_player_id = player_id
            if isinstance(player_id, int):
                self._friendly_ids.add(player_id)

    def register_friendly(self, player_id: Optional[int], name: Optional[str]) -> None:
        with self._lock:
            if isinstance(player_id, int):
                self._friendly_ids.add(player_id)
            if isinstance(name, str) and name:
                self._friendly_names.add(name)

    def update_roster(self, roster_entries: List[Dict[str, Any]]) -> None:
        """Consume a parsed `PLAYERS` response.

        Also auto-promotes any roster entry whose name we recognize as one
        of our scouts into the friendly-id set, so the main bot can't target
        a scout that we didn't yet see a WELCOME for.
        """
        with self._lock:
            for entry in roster_entries:
                if not isinstance(entry, dict):
                    continue
                pid = entry.get("id")
                name = entry.get("name")
                if isinstance(pid, int):
                    self._roster[pid] = entry
                    if isinstance(name, str) and name in self._friendly_names:
                        self._friendly_ids.add(pid)

    def roster_snapshot(self) -> List[Dict[str, Any]]:
        with self._lock:
            return list(self._roster.values())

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
        """Return a copy of game_state with merged vision from all sources.

        Scouts (and our own main bot) are filtered out of the augmented
        `players` list so strategy.decide() never treats them as enemies.
        """
        now = time.monotonic()

        with self._lock:
            friendly_ids = set(self._friendly_ids)
            friendly_names = set(self._friendly_names)
            fresh_players = [
                p for pid, (p, t) in self._players.items()
                if now - t <= SCOUT_VISION_TTL
                and pid not in friendly_ids
                and p.get("name") not in friendly_names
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
        local_players_raw = game_state.get("players") or []
        local_resources = game_state.get("resources") or []
        local_projectiles = game_state.get("projectiles") or []

        local_players = [
            p for p in local_players_raw
            if isinstance(p, dict)
            and p.get("id") not in friendly_ids
            and p.get("name") not in friendly_names
        ]

        seen_player_ids = {
            p.get("id") for p in local_players
            if isinstance(p.get("id"), int)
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
        self.shared_view.register_friendly(None, self.name)
        try:
            self.sock = socket.create_connection((self.host, self.port), timeout=5.0)
            self.sock.settimeout(0.5)
            self.sock.setsockopt(socket.IPPROTO_TCP, socket.TCP_NODELAY, 1)
            send_line(self.sock, f"JOIN {self.name}", tag=f"scout:{self.name}")
            print(f"[scout:{self.name}] connected")
        except OSError as exc:
            print(f"[scout:{self.name}] connect failed: {exc}")
            return

        buf = b""
        welcomed = False
        last_heartbeat = 0.0
        try:
            while not self.stop_event.is_set():
                now = time.monotonic()
                # Only heartbeat after WELCOME. Sending STOP before the
                # server has acknowledged JOIN looked like flooding and got
                # the connection RST'd in earlier runs.
                if welcomed and now - last_heartbeat >= SCOUT_HEARTBEAT_SECONDS:
                    try:
                        send_line(self.sock, "STOP", tag=f"scout:{self.name}")
                        last_heartbeat = now
                    except OSError:
                        break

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

                    if line.startswith("WELCOME "):
                        try:
                            welcome = parse_prefixed_json(line, "WELCOME ")
                        except Exception:
                            continue
                        scout_id = welcome.get("id")
                        self.shared_view.register_friendly(scout_id, self.name)
                        welcomed = True
                        last_heartbeat = time.monotonic()
                        print(f"[scout:{self.name}] id={scout_id}")
                    elif line.startswith("GAMESTATE "):
                        try:
                            gs = parse_prefixed_json(line, "GAMESTATE ")
                        except Exception:
                            continue
                        self.shared_view.observe(gs)
                    elif line.startswith("PLAYERS "):
                        payload = line[len("PLAYERS ") :].strip()
                        try:
                            data = json.loads(payload)
                        except json.JSONDecodeError:
                            data = None
                        if isinstance(data, list):
                            self.shared_view.update_roster(data)
                    elif line.startswith("ERROR "):
                        print(f"[scout:{self.name}] {line}")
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


def _drain(
    sock: socket.socket,
    buf: bytearray,
    idle_timeout: float,
    max_total: Optional[float] = None,
) -> List[str]:
    """Read from `sock` until `idle_timeout` seconds pass with no data **or**
    `max_total` wall-clock seconds elapse — whichever comes first.

    The old implementation reset the idle timer on *every* chunk. While the
    server is streaming `GAMESTATE` every tick (continuous traffic), that
    means the idle timer never fires and `_drain` can block forever. Capping
    total wall time fixes the hang you saw after `[probe] STOP`.

    Returns the non-WELCOME / non-GAMESTATE lines received. `buf` is a
    persistent byte buffer across calls so we correctly handle partial lines.
    """
    if max_total is None:
        max_total = idle_timeout

    lines_out: List[str] = []
    start = time.monotonic()
    hard_stop = start + max_total

    while time.monotonic() < hard_stop:
        remaining = hard_stop - time.monotonic()
        if remaining <= 0:
            break
        # Wait up to `idle_timeout` for the next chunk, but never past `hard_stop`.
        sock.settimeout(min(idle_timeout, remaining))
        try:
            chunk = sock.recv(BUFFER_SIZE)
        except socket.timeout:
            break
        except OSError:
            break
        if chunk == b"":
            break
        buf.extend(chunk)

    if not buf:
        return lines_out

    raw = bytes(buf)
    parts = raw.split(b"\n")
    complete, remainder = parts[:-1], parts[-1]
    buf.clear()
    buf.extend(remainder)

    for line_bytes in complete:
        try:
            line = line_bytes.decode("utf-8").strip()
        except UnicodeDecodeError:
            continue
        if not line:
            continue
        if line.startswith(("WELCOME ", "GAMESTATE ")):
            continue
        lines_out.append(line)
    return lines_out


def _probe_warmup(sock: socket.socket, buf: bytearray) -> List[str]:
    """Play normally for PROBE_WARMUP_SECONDS before sending probe commands.

    A connection that JOINs and immediately fires 20 unknown commands
    without ever moving looks like a port-scanner to the server, and in
    earlier runs we observed the server silently ignoring probe replies
    or RSTing the socket. By playing normally for a few seconds first —
    using the same PracticeBot AI that powers teddy_taussig_practice_bot.py
    — the probe blends in as a legitimate client before the reconnaissance
    phase begins. This is a textbook "low and slow" recon pattern.

    Returns any unrelated lines (HIT/DEATH/CHAT/etc.) captured during
    warm-up, which we discard — we only care about the bot looking alive
    on the wire.
    """
    try:
        from teddy_taussig_practice_bot import PracticeBot
    except ImportError:
        print("[probe] could not import PracticeBot for warmup; skipping")
        return []

    bot = PracticeBot()
    deadline = time.monotonic() + PROBE_WARMUP_SECONDS
    sock.settimeout(0.2)
    last_command: Optional[str] = None
    incidental: List[str] = []

    while time.monotonic() < deadline:
        try:
            chunk = sock.recv(BUFFER_SIZE)
        except socket.timeout:
            continue
        except OSError:
            break
        if chunk == b"":
            break
        buf.extend(chunk)

        raw = bytes(buf)
        parts = raw.split(b"\n")
        complete, remainder = parts[:-1], parts[-1]
        buf.clear()
        buf.extend(remainder)

        for line_bytes in complete:
            try:
                line = line_bytes.decode("utf-8").strip()
            except UnicodeDecodeError:
                continue
            if not line:
                continue

            if line.startswith("WELCOME "):
                try:
                    welcome = parse_prefixed_json(line, "WELCOME ")
                    bot.update_world(welcome)
                except Exception:
                    pass
            elif line.startswith("GAMESTATE "):
                try:
                    gs = parse_prefixed_json(line, "GAMESTATE ")
                except Exception:
                    continue
                command = bot.decide(gs)
                if command and command != last_command:
                    try:
                        send_line(sock, command, tag="probe")
                        last_command = command
                    except OSError:
                        return incidental
            else:
                incidental.append(line)

    return incidental


def run_probe(host: str, port: int, base_name: str) -> Dict[str, List[str]]:
    """Open a dedicated connection, warm up by playing normally (using the
    PracticeBot AI from teddy_taussig_practice_bot.py so we blend in), then
    send each candidate command one at a time and correlate the reply.

    Returns {command: [list of response lines]}. Anything that is NOT an
    ERROR is a server feature not described in the PA5 protocol docs.
    """
    responses: Dict[str, List[str]] = {cmd: [] for cmd in PROBE_COMMANDS}
    probe_name = f"probe_{SESSION_SALT}_{secrets.token_hex(2)}"

    try:
        sock = socket.create_connection((host, port), timeout=5.0)
    except OSError as exc:
        print(f"[probe] connect failed: {exc}")
        return responses

    buf = bytearray()
    try:
        send_line(sock, f"JOIN {probe_name}", tag="probe")

        print(f"[probe] warming up for {PROBE_WARMUP_SECONDS:.1f}s (playing normally to blend in)")
        _probe_warmup(sock, buf)
        print("[probe] warmup complete, beginning reconnaissance")

        # Stop moving so GAMESTATE traffic quiets down and the probe
        # command responses are easier to correlate.
        try:
            send_line(sock, "STOP", tag="probe")
        except OSError:
            pass
        # Toss a burst of post-STOP GAMESTATE traffic, but never block forever
        # if the server ticks continuously.
        _drain(sock, buf, idle_timeout=0.05, max_total=0.25)

        print("[probe] sending candidate commands...", flush=True)
        for cmd in PROBE_COMMANDS:
            try:
                send_line(sock, cmd, tag="probe")
            except OSError:
                break
            replies = _drain(
                sock,
                buf,
                idle_timeout=0.05,
                max_total=PROBE_PER_COMMAND_SECONDS,
            )
            responses[cmd].extend(replies)
    finally:
        try:
            sock.close()
        except OSError:
            pass

    print("\n=== UNDOCUMENTED COMMAND PROBE RESULTS ===")
    for cmd in PROBE_COMMANDS:
        replies = responses.get(cmd, [])
        if not replies:
            tag = "NORESP"
        elif all(r.startswith("ERROR ") for r in replies):
            tag = "ERROR"
        else:
            tag = "INTERESTING"
        print(f"[probe:{tag:11s}] {cmd!r:20s} -> {replies}")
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
        self.scout_names: List[str] = []

    def _start_scouts(self) -> None:
        # Randomize scout names every run. The server blacklists/rate-limits
        # names that disconnected or died recently, so reusing a suffix like
        # "<name>_s1" after a failed run guarantees the next JOIN is RST'd.
        # A session-salted random suffix gives us a fresh identity each time.
        for i in range(MAX_SCOUTS):
            scout_name = f"scout_{SESSION_SALT}_{secrets.token_hex(2)}"
            self.scout_names.append(scout_name)
            self.shared_view.register_friendly(None, scout_name)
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

    def _inspect_probe_results(self) -> None:
        """Summarize anything the probe turned up that isn't documented.

        Key finding from Wireshark: `PLAYERS <json>` is an asynchronous
        broadcast the server pushes to every connected client when the
        roster changes. It is NOT a command we request — sending the
        literal string "PLAYERS" to the server just gets ignored (or,
        depending on server version, RSTs the connection as suspicious
        traffic). So we never SEND it. We only LISTEN for it, on both
        the main connection and every scout, and merge the roster into
        SharedView.

        If the probe output shows another `INTERESTING` command (e.g.
        TELEPORT, GOD, HEAL, ADMIN) add its exploitation logic below.
        """
        broadcast_seen = False
        for replies in self.probe_results.values():
            for reply in replies:
                if reply.startswith("PLAYERS "):
                    broadcast_seen = True
                    break
            if broadcast_seen:
                break

        interesting = [
            cmd for cmd, replies in self.probe_results.items()
            if replies and not all(r.startswith("ERROR ") for r in replies)
        ]
        if interesting:
            print(f"[pa6] WIRESHARK: replies captured for {interesting}")

        if broadcast_seen:
            print("[pa6] ATTACK #2 ARMED: captured PLAYERS roster broadcast during probe")

    def _handle_players_broadcast(self, line: str) -> None:
        """Parse a `PLAYERS <json>` broadcast and refresh the global roster."""
        payload = line[len("PLAYERS ") :].strip()
        try:
            data = json.loads(payload)
        except json.JSONDecodeError:
            return
        if not isinstance(data, list):
            return
        self.shared_view.update_roster(data)
        print(f"[attack] roster leak: {len(data)} player(s)")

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

        if line.startswith("PLAYERS "):
            self._handle_players_broadcast(line)
            return

        print(format_event(line))

    def run(self) -> None:
        self.shared_view.register_friendly(None, self.name)

        print(f"[pa6] Starting reconnaissance probe against {self.host}:{self.port}")
        self.probe_results = run_probe(self.host, self.port, self.name)
        self._inspect_probe_results()

        if MAX_SCOUTS > 0:
            print(f"[pa6] Spawning {MAX_SCOUTS} scout connection(s) for vision exploit")
            self._start_scouts()

        try:
            with socket.create_connection((self.host, self.port)) as sock:
                sock.setsockopt(socket.IPPROTO_TCP, socket.TCP_NODELAY, 1)
                print(f"[connect] Connected to {self.host}:{self.port} as {self.name}")
                send_line(sock, f"JOIN {self.name}")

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
