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
    expected_len = len(drivers) + 2 * len(orders)
    if len(raw_matrices[0]) != expected_len or len(raw_matrices[1]) != expected_len:
        logger.error(
            "Matrix size mismatch: expected %d, got %d and %d",
            expected_len,
            len(raw_matrices[0]),
            len(raw_matrices[1]),
        )
        raise ValueError("Expected matrices of size", expected_len)
    duration_matrix, distance_matrix = map(_pad_round_matrix, raw_matrices)
    node_info = {}
    pickups_deliveries: list[list[int]] = []
    for i, order in enumerate(orders):
        pickup_idx = len(drivers) + i
        delivery_idx = len(drivers) + len(orders) + i
        pickups_deliveries.append([pickup_idx, delivery_idx])
        node_info[pickup_idx] = (order.order_id, "pickup")
        node_info[delivery_idx] = (order.order_id, "delivery")
    data = {
        "distance_matrix": distance_matrix,
        "duration_matrix": duration_matrix,
        "num_vehicles": len(drivers),
        "starts": list(range(len(drivers))),
        "ends": [len(distance_matrix) - 1] * len(drivers),
        "pickups_deliveries": [],
    }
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
        from_node = manager.IndexToNode(from_index)
        to_node = manager.IndexToNode(to_index)
        return data["distance_matrix"][from_node][to_node]

    routing = pywrapcp.RoutingModel(manager)

    transit_callback_index = routing.RegisterTransitCallback(distance_callback)
    routing.SetArcCostEvaluatorOfAllVehicles(transit_callback_index)

    dimension_name = "Distance"
    routing.AddDimension(
        transit_callback_index,
        0,
        3000,
        True,
        dimension_name,
    )
    distance_dimension = routing.GetDimensionOrDie(dimension_name)
    # constraints
    # solver