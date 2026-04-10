import json
import socket
import sys
from typing import Any, Callable, Dict, List, Optional, Tuple


BUFFER_SIZE = 4096


def usage() -> None:
    print("Usage: python3 teddy_taussig_client.py <host> <port> <name>")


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
    print(f"[send] {message}")


def extract_lines(buffer: bytes) -> Tuple[List[bytes], bytes]:
    parts = buffer.split(b"\n")
    complete_lines = parts[:-1]
    remainder = parts[-1]
    return complete_lines, remainder


def parse_prefixed_json(line: str, prefix: str) -> Dict[str, Any]:
    if not line.startswith(prefix):
        raise ValueError(f"Expected message starting with {prefix!r}")

    payload = line[len(prefix) :].strip()
    if not payload:
        raise ValueError(f"Missing JSON payload after {prefix!r}")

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


def handle_event(line: str) -> None:
    print(format_event(line))


def print_welcome(welcome_state: Dict[str, Any]) -> None:
    player_id = welcome_state.get("id")
    position = welcome_state.get("pos")
    map_size = welcome_state.get("map")
    print(f"[welcome] id={player_id} pos={position} map={map_size}")


def handle_message(
    sock: socket.socket,
    line: str,
    welcome_state: Optional[Dict[str, Any]],
    decide_func: Callable[[Dict[str, Any]], Optional[str]],
) -> Optional[Dict[str, Any]]:
    if not line:
        return welcome_state

    if line.startswith("WELCOME "):
        welcome_state = parse_prefixed_json(line, "WELCOME ")
        print_welcome(welcome_state)
        return welcome_state

    if line.startswith("GAMESTATE "):
        game_state = parse_prefixed_json(line, "GAMESTATE ")
        command = decide_func(game_state)

        if command is not None:
            command = command.strip()
            if command:
                send_line(sock, command)

        return welcome_state

    if line.startswith(("HIT ", "DEATH", "KILL ", "RESPAWN ", "CHAT ", "ERROR ")):
        handle_event(line)
        return welcome_state

    print(f"Unknown message from server: {line}")
    return welcome_state


def main() -> None:
    host, port, name = parse_args()

    try:
        from strategy import decide as decide_func
    except ImportError:
        print("Could not import decide from strategy.py. Put strategy.py in this folder.")
        sys.exit(1)

    try:
        with socket.create_connection((host, port)) as sock:
            sock.setsockopt(socket.IPPROTO_TCP, socket.TCP_NODELAY, 1)

            print(f"[connect] Connected to {host}:{port} as {name}")
            send_line(sock, f"JOIN {name}")

            receive_buffer = b""
            welcome_state: Optional[Dict[str, Any]] = None

            while True:
                chunk = sock.recv(BUFFER_SIZE)
                if chunk == b"":
                    print("Server closed the connection.")
                    break

                receive_buffer += chunk
                line_bytes_list, receive_buffer = extract_lines(receive_buffer)

                for line_bytes in line_bytes_list:
                    try:
                        line = line_bytes.decode("utf-8").strip()
                    except UnicodeDecodeError:
                        print("Received non-UTF-8 data from server.")
                        continue

                    try:
                        welcome_state = handle_message(
                            sock, line, welcome_state, decide_func
                        )
                    except json.JSONDecodeError as exc:
                        print(f"Invalid JSON from server: {exc}")
                    except Exception as exc:
                        print(f"Error handling server message {line!r}: {exc}")

    except OSError as exc:
        print(f"Connection error: {exc}")
        sys.exit(1)


if __name__ == "__main__":
    main()
