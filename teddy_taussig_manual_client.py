import http.server
import json
import socket
import sys
import threading
from typing import Callable, Dict, List, Optional, Tuple


BUFFER_SIZE = 4096
CONTROL_PORT = 8765
MOVE_ALIASES = {
    "w": "MOVE 0 -1",
    "a": "MOVE -1 0",
    "s": "MOVE 0 1",
    "d": "MOVE 1 0",
    "wa": "MOVE -1 -1",
    "aw": "MOVE -1 -1",
    "wd": "MOVE 1 -1",
    "dw": "MOVE 1 -1",
    "sa": "MOVE -1 1",
    "as": "MOVE -1 1",
    "sd": "MOVE 1 1",
    "ds": "MOVE 1 1",
}


class ControlHTTPServer(http.server.ThreadingHTTPServer):
    daemon_threads = True
    allow_reuse_address = True

    def __init__(
        self,
        server_address: Tuple[str, int],
        handler_class: type[http.server.BaseHTTPRequestHandler],
        send_command: Callable[[str], None],
    ) -> None:
        super().__init__(server_address, handler_class)
        self.send_command = send_command


class BrowserControlHandler(http.server.BaseHTTPRequestHandler):
    server: ControlHTTPServer

    def _send_json(self, status_code: int, payload: Dict[str, object]) -> None:
        body = json.dumps(payload).encode("utf-8")
        self.send_response(status_code)
        self.send_header("Access-Control-Allow-Origin", "*")
        self.send_header("Access-Control-Allow-Headers", "Content-Type")
        self.send_header("Access-Control-Allow-Methods", "GET, POST, OPTIONS")
        self.send_header("Content-Type", "application/json")
        self.send_header("Content-Length", str(len(body)))
        self.end_headers()
        self.wfile.write(body)

    def do_OPTIONS(self) -> None:
        self.send_response(204)
        self.send_header("Access-Control-Allow-Origin", "*")
        self.send_header("Access-Control-Allow-Headers", "Content-Type")
        self.send_header("Access-Control-Allow-Methods", "GET, POST, OPTIONS")
        self.end_headers()

    def do_GET(self) -> None:
        self._send_json(
            200,
            {
                "ok": True,
                "message": "Browser control bridge is running.",
                "post_to": "/command",
            },
        )

    def do_POST(self) -> None:
        if self.path != "/command":
            self._send_json(404, {"ok": False, "error": "Not found"})
            return

        try:
            content_length = int(self.headers.get("Content-Length", "0"))
            raw_body = self.rfile.read(content_length).decode("utf-8")
            payload = json.loads(raw_body or "{}")
            command = payload.get("command", "")

            if not isinstance(command, str) or not command.strip():
                raise ValueError("Missing command string.")

            self.server.send_command(command)
            self._send_json(200, {"ok": True})
        except Exception as exc:
            self._send_json(400, {"ok": False, "error": str(exc)})

    def log_message(self, format: str, *args: object) -> None:
        return


def usage() -> None:
    print("Usage: python3.14 teddy_taussig_manual_client.py <host> <port> <name>")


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

    return host, port, name


def send_line(sock: socket.socket, message: str, send_lock: threading.Lock) -> None:
    with send_lock:
        sock.sendall((message + "\n").encode("utf-8"))
    print(f"[send] {message}")


def extract_lines(buffer: bytes) -> Tuple[List[bytes], bytes]:
    parts = buffer.split(b"\n")
    return parts[:-1], parts[-1]


def parse_prefixed_json(line: str, prefix: str) -> Dict[str, object]:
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
        _, killer = line.split(" ", 1)
        return f"[event] You died to {killer}"

    if line == "DEATH":
        return "[event] You died"

    if line.startswith("KILL "):
        _, victim = line.split(" ", 1)
        return f"[event] You eliminated {victim}"

    if line.startswith("RESPAWN "):
        _, x, y = line.split(" ", 2)
        return f"[event] Respawned at ({x}, {y})"

    if line.startswith("CHAT "):
        _, sender, message = line.split(" ", 2)
        return f"[chat] {sender}: {message}"

    if line.startswith("ERROR "):
        _, message = line.split(" ", 1)
        return f"[error] {message}"

    return f"[event] {line}"


def print_welcome(welcome_state: Dict[str, object]) -> None:
    print(
        f"[welcome] id={welcome_state.get('id')} pos={welcome_state.get('pos')} "
        f"map={welcome_state.get('map')}"
    )


def print_gamestate(game_state: Dict[str, object]) -> None:
    you = game_state.get("you")
    if not isinstance(you, dict):
        print("[state] Received GAMESTATE")
        return

    tick = game_state.get("tick")
    position = you.get("pos")
    hp = you.get("hp")
    score = you.get("score")
    cooldown = you.get("cd")
    alive = you.get("alive")
    resources = game_state.get("resources")
    players = game_state.get("players")
    projectiles = game_state.get("projectiles")

    resource_count = len(resources) if isinstance(resources, list) else "?"
    player_count = len(players) if isinstance(players, list) else "?"
    projectile_count = len(projectiles) if isinstance(projectiles, list) else "?"

    print(
        f"[state] tick={tick} pos={position} hp={hp} score={score} cd={cooldown} "
        f"alive={alive} players={player_count} resources={resource_count} "
        f"projectiles={projectile_count}"
    )


def receive_loop(sock: socket.socket, stop_event: threading.Event) -> None:
    receive_buffer = b""

    while not stop_event.is_set():
        try:
            chunk = sock.recv(BUFFER_SIZE)
        except OSError as exc:
            if not stop_event.is_set():
                print(f"[error] Receive failed: {exc}")
            return

        if chunk == b"":
            print("[disconnect] Server closed the connection.")
            stop_event.set()
            return

        receive_buffer += chunk
        line_bytes_list, receive_buffer = extract_lines(receive_buffer)

        for line_bytes in line_bytes_list:
            try:
                line = line_bytes.decode("utf-8").strip()
            except UnicodeDecodeError:
                print("[error] Received non-UTF-8 data from server.")
                continue

            if not line:
                continue

            try:
                if line.startswith("WELCOME "):
                    print_welcome(parse_prefixed_json(line, "WELCOME "))
                elif line.startswith("GAMESTATE "):
                    print_gamestate(parse_prefixed_json(line, "GAMESTATE "))
                else:
                    print(format_event(line))
            except Exception as exc:
                print(f"[error] Failed to handle message {line!r}: {exc}")


def parse_manual_command(user_input: str) -> str:
    command = user_input.strip()
    if not command:
        return ""

    lowered = command.lower()
    if lowered in MOVE_ALIASES:
        return MOVE_ALIASES[lowered]

    if lowered == "stop":
        return "STOP"

    if lowered.startswith("move "):
        _, dx, dy = command.split(maxsplit=2)
        return f"MOVE {dx} {dy}"

    if lowered.startswith("shoot "):
        _, dx, dy = command.split(maxsplit=2)
        return f"SHOOT {dx} {dy}"

    if lowered.startswith("chat "):
        return f"CHAT {command[5:]}"

    return command


def print_controls() -> None:
    print("Manual controls:")
    print("  w/a/s/d or diagonals like wd, sa")
    print("  move <dx> <dy>")
    print("  shoot <dx> <dy>")
    print("  stop")
    print("  chat <message>")
    print("  quit")


def print_browser_controls() -> None:
    print("Browser controls:")
    print(f"  local bridge: http://127.0.0.1:{CONTROL_PORT}")
    print("  paste teddy_taussig_browser_controls.js into the spectator page console")
    print("  WASD moves, arrow keys shoot, Shift stops")


def start_browser_control_server(
    send_command: Callable[[str], None]
) -> Tuple[Optional[ControlHTTPServer], Optional[threading.Thread]]:
    try:
        httpd = ControlHTTPServer(
            ("127.0.0.1", CONTROL_PORT), BrowserControlHandler, send_command
        )
    except OSError as exc:
        print(f"[warn] Browser control bridge not started: {exc}")
        return None, None

    server_thread = threading.Thread(target=httpd.serve_forever, daemon=True)
    server_thread.start()
    print_browser_controls()
    return httpd, server_thread


def main() -> None:
    host, port, name = parse_args()

    stop_event = threading.Event()
    send_lock = threading.Lock()
    httpd: Optional[ControlHTTPServer] = None

    try:
        with socket.create_connection((host, port)) as sock:
            sock.setsockopt(socket.IPPROTO_TCP, socket.TCP_NODELAY, 1)
            print(f"[connect] Connected to {host}:{port} as {name}")
            send_line(sock, f"JOIN {name}", send_lock)
            print_controls()

            def dispatch_command(raw_input: str) -> None:
                message = parse_manual_command(raw_input)
                if message:
                    send_line(sock, message, send_lock)

            httpd, _ = start_browser_control_server(dispatch_command)

            receiver = threading.Thread(
                target=receive_loop, args=(sock, stop_event), daemon=True
            )
            receiver.start()

            while not stop_event.is_set():
                try:
                    user_input = input("> ").strip()
                except EOFError:
                    user_input = "quit"
                except KeyboardInterrupt:
                    print()
                    user_input = "quit"

                if not user_input:
                    continue

                if user_input.lower() == "quit":
                    stop_event.set()
                    break

                try:
                    dispatch_command(user_input)
                except ValueError:
                    print("[error] Invalid command format.")
                    print_controls()

    except OSError as exc:
        print(f"Connection error: {exc}")
        sys.exit(1)
    finally:
        if httpd is not None:
            httpd.shutdown()
            httpd.server_close()


if __name__ == "__main__":
    main()
