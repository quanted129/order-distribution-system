import logging
from dataclasses import dataclass
from typing import Literal

from ortools.constraint_solver import pywrapcp

logger = logging.getLogger(__name__)


@dataclass(frozen=True)
class SolverOrder:
    order_id: int
    pickup_lat: float
    pickup_lon: float
    delivery_lat: float
    delivery_lon: float


@dataclass(frozen=True)
class SolverDriver:
    driver_id: int
    lat: float
    lon: float


@dataclass(frozen=True)
class StopPoint:
    order_id: int
    stop_type: Literal["pickup", "delivery"]
    cumulative_distance_m: int


@dataclass(frozen=True)
class DriverRoute:
    driver_id: int
    stops: list[StopPoint]
    distance_m: int


def _pad_round_matrix(matrix: list[list[float]]) -> list[list[int]]:
    new_matrix = [[round(cell) for cell in row] + [0] for row in matrix]
    new_matrix.append([0 for _ in range(len(matrix) + 1)])
    return new_matrix


def _prepare_data_for_solver(
    drivers: list[SolverDriver],
    orders: list[SolverOrder],
    raw_matrices: tuple[list[list[float]], list[list[float]]],
) -> tuple[dict, dict[int, tuple[int, Literal["pickup", "delivery"]]]]:
    duration_matrix, distance_matrix = map(_pad_round_matrix, raw_matrices)
    data = {
        "distance_matrix": distance_matrix,
        "duration_matrix": duration_matrix,
        "num_vehicles": len(drivers),
        "starts": list(range(len(drivers))),
        "ends": [len(distance_matrix) - 1] * len(drivers),
        "pickups_deliveries": [
            [len(drivers) + k, len(drivers) + len(orders) + k]
            for k in range(len(orders))
        ],
    }
    node_info = {}
    for i in range(len(drivers), len(drivers) + len(orders)):
        node_info[i] = (orders[i].order_id, "pickup")
        node_info[i + len(orders)] = (orders[i].order_id, "delivery")
    return data, node_info


def build_coordinates(
    drivers: list[SolverDriver], orders: list[SolverOrder]
) -> list[tuple[float, float]]:
    coords = []
    for driver in drivers:
        coords.append((driver.lat, driver.lon))
    for order in orders:
        coords.append((order.pickup_lat, order.pickup_lon))
    for order in orders:
        coords.append((order.delivery_lat, order.delivery_lon))
    return coords


def solve(
    drivers: list[SolverDriver],
    orders: list[SolverOrder],
    raw_matrices: tuple[list[list[float]], list[list[float]]],
) -> list[DriverRoute] | None:
    if not drivers or not orders:
        return None
    data, node_info = _prepare_data_for_solver(drivers, orders, raw_matrices)
    manager = pywrapcp.RoutingIndexManager(
        len(data["distance_matrix"]), data["num_vehicles"], data["starts"], data["ends"]
    )

    def distance_callback(from_index: int, to_index: int) -> int:
        """Returns the travel time between the two nodes."""
        from_node = manager.IndexToNode(from_index)
        to_node = manager.IndexToNode(to_index)
        return data["distance_matrix"][from_node][to_node]

    routing = pywrapcp.RoutingModel(manager)
