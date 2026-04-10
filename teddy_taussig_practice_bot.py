import heapq
import json
import math
import socket
import sys
from typing import Any, Dict, List, Optional, Tuple


BUFFER_SIZE = 4096
RESOURCE_REACHED_DISTANCE = 30.0
PATROL_REACHED_DISTANCE = 45.0
SHOOT_RANGE = 260.0
BOT_RADIUS = 18.0
WALL_AVOID_DISTANCE = 28.0
WALL_REPULSION = 0.55
DETOUR_PADDING = 28.0
DETOUR_REACHED_DISTANCE = 24.0
STUCK_MOVEMENT_EPSILON = 1.5
STUCK_PROGRESS_EPSILON = 1.0
STUCK_TICK_LIMIT = 6
RECOVERY_TICKS = 8
RECOVERY_AWAY_FORCE = 0.35
GRID_CELL_SIZE = 60.0
PATH_TARGET_CHANGE_DISTANCE = 50.0
PATH_REPLAN_INTERVAL = 10
PATH_WAYPOINT_REACHED_DISTANCE = 28.0

Wall = Tuple[float, float, float, float]


def usage() -> None:
    print("Usage: python3 teddy_taussig_practice_bot.py <host> <port> <name>")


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

    return host, port, name


def send_line(sock: socket.socket, message: str) -> None:
    sock.sendall((message + "\n").encode("utf-8"))
    print(f"[send] {message}")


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


def distance(a: Tuple[float, float], b: Tuple[float, float]) -> float:
    return math.hypot(b[0] - a[0], b[1] - a[1])


def unit_vector(a: Tuple[float, float], b: Tuple[float, float]) -> Tuple[float, float]:
    dx = b[0] - a[0]
    dy = b[1] - a[1]
    magnitude = math.hypot(dx, dy)
    if magnitude == 0:
        return 0.0, 0.0
    return dx / magnitude, dy / magnitude


def parse_move_command(command: Optional[str]) -> Optional[Tuple[float, float]]:
    if command is None or not command.startswith("MOVE "):
        return None

    parts = command.split()
    if len(parts) != 3:
        return None

    try:
        return float(parts[1]), float(parts[2])
    except ValueError:
        return None


def as_point(value: Any) -> Optional[Tuple[float, float]]:
    if not isinstance(value, list) or len(value) < 2:
        return None

    try:
        return float(value[0]), float(value[1])
    except (TypeError, ValueError):
        return None


def parse_walls(value: Any) -> List[Wall]:
    walls: List[Wall] = []
    if not isinstance(value, list):
        return walls

    for wall in value:
        if not isinstance(wall, list) or len(wall) < 4:
            continue
        try:
            walls.append(
                (float(wall[0]), float(wall[1]), float(wall[2]), float(wall[3]))
            )
        except (TypeError, ValueError):
            continue

    return walls


def clamp(value: float, low: float, high: float) -> float:
    return max(low, min(high, value))


def point_in_rect(point: Tuple[float, float], wall: Wall, padding: float = 0.0) -> bool:
    x, y = point
    wx, wy, ww, wh = wall
    return (
        wx - padding <= x <= wx + ww + padding
        and wy - padding <= y <= wy + wh + padding
    )


def ccw(a: Tuple[float, float], b: Tuple[float, float], c: Tuple[float, float]) -> bool:
    return (c[1] - a[1]) * (b[0] - a[0]) > (b[1] - a[1]) * (c[0] - a[0])


def segments_intersect(
    a: Tuple[float, float],
    b: Tuple[float, float],
    c: Tuple[float, float],
    d: Tuple[float, float],
) -> bool:
    return ccw(a, c, d) != ccw(b, c, d) and ccw(a, b, c) != ccw(a, b, d)


def segment_intersects_rect(
    start: Tuple[float, float], end: Tuple[float, float], wall: Wall, padding: float = 0.0
) -> bool:
    wx, wy, ww, wh = wall
    corners = [
        (wx - padding, wy - padding),
        (wx + ww + padding, wy - padding),
        (wx + ww + padding, wy + wh + padding),
        (wx - padding, wy + wh + padding),
    ]

    if point_in_rect(start, wall, padding) or point_in_rect(end, wall, padding):
        return True

    edges = [
        (corners[0], corners[1]),
        (corners[1], corners[2]),
        (corners[2], corners[3]),
        (corners[3], corners[0]),
    ]
    return any(segments_intersect(start, end, edge_start, edge_end) for edge_start, edge_end in edges)


class PracticeBot:
    def __init__(self) -> None:
        self.last_move_command: Optional[str] = None
        self.patrol_index = 0
        self.map_size: Tuple[float, float] = (1200.0, 900.0)
        self.walls: List[Wall] = []
        self.active_detour: Optional[Tuple[float, float]] = None
        self.last_position: Optional[Tuple[float, float]] = None
        self.last_target: Optional[Tuple[float, float]] = None
        self.last_target_distance: Optional[float] = None
        self.stuck_ticks = 0
        self.recovery_command: Optional[str] = None
        self.recovery_ticks_remaining = 0
        self.recovery_turn_sign = 1.0
        self.recovery_attempts = 0
        self.current_path: List[Tuple[float, float]] = []
        self.path_target: Optional[Tuple[float, float]] = None
        self.path_replan_ticks = 0

    def update_world(self, welcome_state: Dict[str, Any]) -> None:
        map_size = welcome_state.get("map")
        if isinstance(map_size, list) and len(map_size) >= 2:
            try:
                self.map_size = (float(map_size[0]), float(map_size[1]))
            except (TypeError, ValueError):
                pass

        self.walls = parse_walls(welcome_state.get("walls"))

    def reset_navigation(self) -> None:
        self.last_move_command = None
        self.active_detour = None
        self.last_position = None
        self.last_target = None
        self.last_target_distance = None
        self.stuck_ticks = 0
        self.recovery_command = None
        self.recovery_ticks_remaining = 0
        self.recovery_attempts = 0
        self.current_path = []
        self.path_target = None
        self.path_replan_ticks = 0

    def choose_shot(self, you_pos: Tuple[float, float], players: Any) -> Optional[str]:
        if not isinstance(players, list):
            return None

        best_enemy: Optional[Tuple[float, float]] = None
        best_distance = float("inf")

        for player in players:
            if not isinstance(player, dict):
                continue

            enemy_pos = as_point(player.get("pos"))
            if enemy_pos is None:
                continue

            enemy_distance = distance(you_pos, enemy_pos)
            if enemy_distance < best_distance:
                best_distance = enemy_distance
                best_enemy = enemy_pos

        if best_enemy is None or best_distance > SHOOT_RANGE:
            return None

        dx, dy = unit_vector(you_pos, best_enemy)
        return f"SHOOT {dx:.3f} {dy:.3f}"

    def choose_resource_target(
        self, you_pos: Tuple[float, float], resources: Any
    ) -> Optional[Tuple[float, float]]:
        if not isinstance(resources, list) or not resources:
            return None

        best_target: Optional[Tuple[float, float]] = None
        best_score = float("-inf")

        for resource in resources:
            if not isinstance(resource, dict):
                continue

            resource_pos = as_point(resource.get("pos"))
            if resource_pos is None:
                continue

            value = resource.get("v", 10)
            if not isinstance(value, (int, float)):
                value = 10

            resource_distance = distance(you_pos, resource_pos)
            score = float(value) * 12.0 - resource_distance

            if score > best_score:
                best_score = score
                best_target = resource_pos

        return best_target

    def patrol_target(self, map_size: Any, you_pos: Tuple[float, float]) -> Tuple[float, float]:
        width, height = self.map_size

        if isinstance(map_size, list) and len(map_size) >= 2:
            try:
                width = float(map_size[0])
                height = float(map_size[1])
            except (TypeError, ValueError):
                pass

        waypoints = [
            (width * 0.20, height * 0.20),
            (width * 0.80, height * 0.20),
            (width * 0.80, height * 0.80),
            (width * 0.20, height * 0.80),
            (width * 0.50, height * 0.50),
        ]

        target = waypoints[self.patrol_index % len(waypoints)]
        if distance(you_pos, target) <= PATROL_REACHED_DISTANCE:
            self.patrol_index += 1
            target = waypoints[self.patrol_index % len(waypoints)]
        return target

    def grid_shape(self) -> Tuple[int, int]:
        width = max(1, int(math.ceil(self.map_size[0] / GRID_CELL_SIZE)))
        height = max(1, int(math.ceil(self.map_size[1] / GRID_CELL_SIZE)))
        return width, height

    def point_to_cell(self, point: Tuple[float, float]) -> Tuple[int, int]:
        grid_width, grid_height = self.grid_shape()
        cell_x = int(clamp(point[0] / GRID_CELL_SIZE, 0, grid_width - 1))
        cell_y = int(clamp(point[1] / GRID_CELL_SIZE, 0, grid_height - 1))
        return cell_x, cell_y

    def cell_center(self, cell: Tuple[int, int]) -> Tuple[float, float]:
        x = min(self.map_size[0] - BOT_RADIUS, (cell[0] + 0.5) * GRID_CELL_SIZE)
        y = min(self.map_size[1] - BOT_RADIUS, (cell[1] + 0.5) * GRID_CELL_SIZE)
        return max(BOT_RADIUS, x), max(BOT_RADIUS, y)

    def is_cell_blocked(self, cell: Tuple[int, int]) -> bool:
        center = self.cell_center(cell)
        return any(point_in_rect(center, wall, BOT_RADIUS + 6.0) for wall in self.walls)

    def cell_neighbors(self, cell: Tuple[int, int]) -> List[Tuple[int, int]]:
        grid_width, grid_height = self.grid_shape()
        start_center = self.cell_center(cell)
        neighbors: List[Tuple[int, int]] = []

        for dx in (-1, 0, 1):
            for dy in (-1, 0, 1):
                if dx == 0 and dy == 0:
                    continue

                neighbor = (cell[0] + dx, cell[1] + dy)
                if not (0 <= neighbor[0] < grid_width and 0 <= neighbor[1] < grid_height):
                    continue
                if self.is_cell_blocked(neighbor):
                    continue

                end_center = self.cell_center(neighbor)
                if self.is_blocked(start_center, end_center):
                    continue

                neighbors.append(neighbor)

        return neighbors

    def nearest_open_cell(
        self, desired_cell: Tuple[int, int], target_point: Tuple[float, float]
    ) -> Optional[Tuple[int, int]]:
        if not self.is_cell_blocked(desired_cell):
            return desired_cell

        grid_width, grid_height = self.grid_shape()
        best_cell: Optional[Tuple[int, int]] = None
        best_score = float("inf")

        for radius in range(1, 5):
            found_any = False
            for x in range(max(0, desired_cell[0] - radius), min(grid_width, desired_cell[0] + radius + 1)):
                for y in range(max(0, desired_cell[1] - radius), min(grid_height, desired_cell[1] + radius + 1)):
                    if max(abs(x - desired_cell[0]), abs(y - desired_cell[1])) != radius:
                        continue
                    candidate = (x, y)
                    if self.is_cell_blocked(candidate):
                        continue
                    found_any = True
                    score = distance(self.cell_center(candidate), target_point)
                    if score < best_score:
                        best_score = score
                        best_cell = candidate
            if found_any:
                return best_cell

        return best_cell

    def reconstruct_cell_path(
        self,
        came_from: Dict[Tuple[int, int], Tuple[int, int]],
        current: Tuple[int, int],
    ) -> List[Tuple[int, int]]:
        path = [current]
        while current in came_from:
            current = came_from[current]
            path.append(current)
        path.reverse()
        return path

    def compress_path(
        self, start: Tuple[float, float], waypoints: List[Tuple[float, float]], target: Tuple[float, float]
    ) -> List[Tuple[float, float]]:
        if not waypoints:
            return []

        compressed: List[Tuple[float, float]] = []
        anchor = start
        index = 0

        while index < len(waypoints):
            furthest = index
            while furthest + 1 < len(waypoints) and not self.is_blocked(anchor, waypoints[furthest + 1]):
                furthest += 1

            compressed.append(waypoints[furthest])
            anchor = waypoints[furthest]
            index = furthest + 1

        if compressed and not self.is_blocked(compressed[-1], target):
            compressed.append(target)

        return compressed

    def find_path(
        self, start: Tuple[float, float], target: Tuple[float, float]
    ) -> List[Tuple[float, float]]:
        if not self.is_blocked(start, target):
            return [target]

        start_cell = self.nearest_open_cell(self.point_to_cell(start), start)
        goal_cell = self.nearest_open_cell(self.point_to_cell(target), target)
        if start_cell is None or goal_cell is None:
            return []

        open_heap: List[Tuple[float, Tuple[int, int]]] = []
        heapq.heappush(open_heap, (0.0, start_cell))
        came_from: Dict[Tuple[int, int], Tuple[int, int]] = {}
        g_score: Dict[Tuple[int, int], float] = {start_cell: 0.0}

        while open_heap:
            _, current = heapq.heappop(open_heap)
            if current == goal_cell:
                cell_path = self.reconstruct_cell_path(came_from, current)
                waypoint_centers = [self.cell_center(cell) for cell in cell_path[1:]]
                return self.compress_path(start, waypoint_centers, target)

            current_center = self.cell_center(current)
            for neighbor in self.cell_neighbors(current):
                neighbor_center = self.cell_center(neighbor)
                step_cost = distance(current_center, neighbor_center)
                tentative_g = g_score[current] + step_cost
                if tentative_g >= g_score.get(neighbor, float("inf")):
                    continue

                came_from[neighbor] = current
                g_score[neighbor] = tentative_g
                heuristic = distance(neighbor_center, self.cell_center(goal_cell))
                heapq.heappush(open_heap, (tentative_g + heuristic, neighbor))

        return []

    def plan_path(
        self, you_pos: Tuple[float, float], target: Tuple[float, float]
    ) -> None:
        self.current_path = self.find_path(you_pos, target)
        self.path_target = target
        self.path_replan_ticks = PATH_REPLAN_INTERVAL

    def should_replan_path(
        self, you_pos: Tuple[float, float], target: Tuple[float, float]
    ) -> bool:
        if not self.current_path or self.path_target is None:
            return True
        if distance(self.path_target, target) > PATH_TARGET_CHANGE_DISTANCE:
            return True
        if self.path_replan_ticks <= 0:
            return True
        if self.current_path and distance(you_pos, self.current_path[0]) <= PATH_WAYPOINT_REACHED_DISTANCE:
            return False
        return False

    def nearest_wall(
        self, position: Tuple[float, float], target: Optional[Tuple[float, float]] = None
    ) -> Optional[Wall]:
        if not self.walls:
            return None

        candidate_walls = self.walls
        if target is not None:
            blocking_walls = [
                wall
                for wall in self.walls
                if segment_intersects_rect(position, target, wall, BOT_RADIUS)
            ]
            if blocking_walls:
                candidate_walls = blocking_walls

        return min(
            candidate_walls,
            key=lambda wall: distance(
                position,
                (
                    clamp(position[0], wall[0], wall[0] + wall[2]),
                    clamp(position[1], wall[1], wall[1] + wall[3]),
                ),
            ),
        )

    def is_blocked(self, start: Tuple[float, float], end: Tuple[float, float]) -> bool:
        return any(
            segment_intersects_rect(start, end, wall, BOT_RADIUS)
            for wall in self.walls
        )

    def choose_detour(
        self, start: Tuple[float, float], target: Tuple[float, float]
    ) -> Optional[Tuple[float, float]]:
        blocking_wall = self.nearest_wall(start, target)
        if blocking_wall is None:
            return None
        wx, wy, ww, wh = blocking_wall
        width, height = self.map_size
        candidates = [
            (wx - DETOUR_PADDING, wy - DETOUR_PADDING),
            (wx + ww + DETOUR_PADDING, wy - DETOUR_PADDING),
            (wx - DETOUR_PADDING, wy + wh + DETOUR_PADDING),
            (wx + ww + DETOUR_PADDING, wy + wh + DETOUR_PADDING),
            (wx - DETOUR_PADDING, start[1]),
            (wx + ww + DETOUR_PADDING, start[1]),
            (start[0], wy - DETOUR_PADDING),
            (start[0], wy + wh + DETOUR_PADDING),
        ]

        valid_candidates: List[Tuple[float, float]] = []
        for candidate in candidates:
            clamped = (
                clamp(candidate[0], BOT_RADIUS, width - BOT_RADIUS),
                clamp(candidate[1], BOT_RADIUS, height - BOT_RADIUS),
            )
            if point_in_rect(clamped, blocking_wall, BOT_RADIUS):
                continue
            if self.is_blocked(start, clamped):
                continue
            valid_candidates.append(clamped)

        if not valid_candidates:
            return None

        return min(
            valid_candidates,
            key=lambda candidate: distance(start, candidate) + distance(candidate, target),
        )

    def choose_recovery_command(
        self, you_pos: Tuple[float, float], target: Tuple[float, float]
    ) -> str:
        desired_dx, desired_dy = unit_vector(you_pos, target)
        wall = self.nearest_wall(you_pos, target)

        if wall is None:
            tangent_dx = -desired_dy * self.recovery_turn_sign
            tangent_dy = desired_dx * self.recovery_turn_sign
            return self.normalize_move_command(tangent_dx, tangent_dy)

        wx, wy, ww, wh = wall
        nearest_x = clamp(you_pos[0], wx, wx + ww)
        nearest_y = clamp(you_pos[1], wy, wy + wh)
        away_dx = you_pos[0] - nearest_x
        away_dy = you_pos[1] - nearest_y
        away_mag = math.hypot(away_dx, away_dy)
        if away_mag > 0:
            away_dx /= away_mag
            away_dy /= away_mag

        tangent_options: List[Tuple[float, float]] = []
        if ww >= wh:
            tangent_options = [(1.0, 0.0), (-1.0, 0.0)]
        else:
            tangent_options = [(0.0, 1.0), (0.0, -1.0)]

        scored_options: List[Tuple[float, Tuple[float, float]]] = []
        for tangent_dx, tangent_dy in tangent_options:
            candidate_dx = tangent_dx + away_dx * RECOVERY_AWAY_FORCE
            candidate_dy = tangent_dy + away_dy * RECOVERY_AWAY_FORCE
            candidate_mag = math.hypot(candidate_dx, candidate_dy)
            if candidate_mag == 0:
                continue

            candidate_dx /= candidate_mag
            candidate_dy /= candidate_mag
            projected_position = (
                you_pos[0] + candidate_dx * 60.0,
                you_pos[1] + candidate_dy * 60.0,
            )
            score = distance(projected_position, target)

            alignment = candidate_dx * desired_dx + candidate_dy * desired_dy
            score -= alignment * 18.0

            if tangent_dx * self.recovery_turn_sign + tangent_dy * self.recovery_turn_sign > 0:
                score -= 4.0

            scored_options.append((score, (candidate_dx, candidate_dy)))

        if scored_options:
            recovery_dx, recovery_dy = min(scored_options, key=lambda item: item[0])[1]
            return self.normalize_move_command(recovery_dx, recovery_dy)

        tangent_dx = -desired_dy * self.recovery_turn_sign
        tangent_dy = desired_dx * self.recovery_turn_sign
        return self.normalize_move_command(tangent_dx, tangent_dy)

    def normalize_move_command(self, dx: float, dy: float) -> str:
        magnitude = math.hypot(dx, dy)
        if magnitude == 0:
            return "STOP"
        return f"MOVE {dx / magnitude:.3f} {dy / magnitude:.3f}"

    def is_immediate_reverse(self, command: Optional[str]) -> bool:
        new_vector = parse_move_command(command)
        old_vector = parse_move_command(self.last_move_command)
        if new_vector is None or old_vector is None:
            return False

        dot_product = new_vector[0] * old_vector[0] + new_vector[1] * old_vector[1]
        return dot_product < -0.92

    def maybe_start_recovery(
        self, you_pos: Tuple[float, float], target: Tuple[float, float]
    ) -> None:
        target_distance = distance(you_pos, target)

        if self.last_position is None or self.last_target is None:
            self.last_position = you_pos
            self.last_target = target
            self.last_target_distance = target_distance
            self.stuck_ticks = 0
            return

        moved_distance = distance(self.last_position, you_pos)
        previous_target_distance = self.last_target_distance
        target_changed = distance(self.last_target, target) > 40.0

        self.last_position = you_pos
        self.last_target = target
        self.last_target_distance = target_distance

        if target_changed or previous_target_distance is None:
            self.stuck_ticks = 0
            return

        made_progress = previous_target_distance - target_distance
        if (
            moved_distance <= STUCK_MOVEMENT_EPSILON
            and made_progress <= STUCK_PROGRESS_EPSILON
            and target_distance > RESOURCE_REACHED_DISTANCE
        ):
            self.stuck_ticks += 1
        else:
            self.stuck_ticks = 0
            self.recovery_attempts = 0
            return

        if self.stuck_ticks < STUCK_TICK_LIMIT:
            return

        self.stuck_ticks = 0
        self.active_detour = None
        self.recovery_attempts += 1
        if self.recovery_attempts >= 3:
            self.recovery_turn_sign *= -1.0
            self.recovery_attempts = 0
        self.recovery_command = self.choose_recovery_command(you_pos, target)
        self.recovery_ticks_remaining = RECOVERY_TICKS + 4

    def avoid_walls(
        self, position: Tuple[float, float], direction: Tuple[float, float]
    ) -> Tuple[float, float]:
        dx, dy = direction
        width, height = self.map_size

        if position[0] < WALL_AVOID_DISTANCE:
            dx += WALL_REPULSION * (1.0 - position[0] / WALL_AVOID_DISTANCE)
        elif position[0] > width - WALL_AVOID_DISTANCE:
            dx -= WALL_REPULSION * (
                1.0 - (width - position[0]) / WALL_AVOID_DISTANCE
            )

        if position[1] < WALL_AVOID_DISTANCE:
            dy += WALL_REPULSION * (1.0 - position[1] / WALL_AVOID_DISTANCE)
        elif position[1] > height - WALL_AVOID_DISTANCE:
            dy -= WALL_REPULSION * (
                1.0 - (height - position[1]) / WALL_AVOID_DISTANCE
            )

        for wall in self.walls:
            wx, wy, ww, wh = wall
            nearest_x = clamp(position[0], wx, wx + ww)
            nearest_y = clamp(position[1], wy, wy + wh)
            offset_x = position[0] - nearest_x
            offset_y = position[1] - nearest_y
            wall_distance = math.hypot(offset_x, offset_y)

            if wall_distance == 0:
                wall_distance = 0.001

            if wall_distance >= WALL_AVOID_DISTANCE:
                continue

            strength = WALL_REPULSION * (1.0 - wall_distance / WALL_AVOID_DISTANCE)
            dx += (offset_x / wall_distance) * strength
            dy += (offset_y / wall_distance) * strength

        magnitude = math.hypot(dx, dy)
        if magnitude == 0:
            return direction
        return dx / magnitude, dy / magnitude

    def move_command(
        self, you_pos: Tuple[float, float], target: Tuple[float, float]
    ) -> Optional[str]:
        self.path_replan_ticks -= 1

        while self.current_path and distance(you_pos, self.current_path[0]) <= PATH_WAYPOINT_REACHED_DISTANCE:
            self.current_path.pop(0)

        if not self.is_blocked(you_pos, target):
            self.current_path = []
            self.path_target = target
            steering_target = target
        else:
            if self.should_replan_path(you_pos, target):
                self.plan_path(you_pos, target)

            steering_target = self.current_path[0] if self.current_path else target

            if self.current_path and not self.is_blocked(you_pos, target):
                self.current_path = []
                steering_target = target

        dx, dy = unit_vector(you_pos, steering_target)
        if dx == 0.0 and dy == 0.0:
            return None
        return self.normalize_move_command(dx, dy)

    def decide(self, game_state: Dict[str, Any]) -> Optional[str]:
        you = game_state.get("you")
        if not isinstance(you, dict):
            return None

        if not you.get("alive", False):
            self.reset_navigation()
            return None

        you_pos = as_point(you.get("pos"))
        if you_pos is None:
            return None

        cooldown = you.get("cd", 0)
        if isinstance(cooldown, (int, float)) and cooldown == 0:
            shot = self.choose_shot(you_pos, game_state.get("players"))
            if shot is not None:
                return shot

        resource_target = self.choose_resource_target(you_pos, game_state.get("resources"))
        if resource_target is not None:
            if distance(you_pos, resource_target) <= RESOURCE_REACHED_DISTANCE:
                self.last_position = you_pos
                self.last_target = resource_target
                self.last_target_distance = 0.0
                self.stuck_ticks = 0
                self.recovery_attempts = 0
                self.current_path = []
                self.path_target = None
                return None
            move = self.move_command(you_pos, resource_target)
        else:
            move = self.move_command(you_pos, self.patrol_target(game_state.get("map"), you_pos))

        if move == self.last_move_command:
            return None

        self.last_move_command = move
        return move


def print_welcome(welcome_state: Dict[str, Any]) -> None:
    print(
        f"[welcome] id={welcome_state.get('id')} pos={welcome_state.get('pos')} "
        f"map={welcome_state.get('map')}"
    )


def main() -> None:
    host, port, name = parse_args()
    bot = PracticeBot()

    try:
        with socket.create_connection((host, port)) as sock:
            sock.setsockopt(socket.IPPROTO_TCP, socket.TCP_NODELAY, 1)
            print(f"[connect] Connected to {host}:{port} as {name}")
            send_line(sock, f"JOIN {name}")

            receive_buffer = b""

            while True:
                chunk = sock.recv(BUFFER_SIZE)
                if chunk == b"":
                    print("[disconnect] Server closed the connection.")
                    break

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
                            welcome_state = parse_prefixed_json(line, "WELCOME ")
                            bot.update_world(welcome_state)
                            print_welcome(welcome_state)
                        elif line.startswith("GAMESTATE "):
                            command = bot.decide(parse_prefixed_json(line, "GAMESTATE "))
                            if command:
                                send_line(sock, command)
                        else:
                            print(format_event(line))
                    except Exception as exc:
                        print(f"[error] Failed to handle message {line!r}: {exc}")

    except OSError as exc:
        print(f"Connection error: {exc}")
        sys.exit(1)


if __name__ == "__main__":
    main()
