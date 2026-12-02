import logging
from dataclasses import dataclass
from typing import Literal

from ortools.constraint_solver import pywrapcp, routing_enums_pb2

logger = logging.getLogger(__name__)

SERVICE_TIME_SECONDS = 180
FULL_DAY_SECONDS = 86400
EARLIEST_PICKUP_DELTA_SECONDS = 5400


@dataclass(frozen=True)
class SolverOrder:
    order_id: int
    pickup_lat: float
    pickup_lon: float
    delivery_lat: float
    delivery_lon: float
    start_sec: int
    end_sec: int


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
    eta_sec: int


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
        raise ValueError(f"Expected matrices of size {expected_len}")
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
        "pickups_deliveries": pickups_deliveries,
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


def print_solution(data, manager, routing, solution):
    """Prints solution on console."""
    print(f"Objective: {solution.ObjectiveValue()}")
    time_dimension = routing.GetDimensionOrDie("Time")
    total_time = 0
    for vehicle_id in range(data["num_vehicles"]):
        if not routing.IsVehicleUsed(solution, vehicle_id):
            continue
        index = routing.Start(vehicle_id)
        plan_output = f"Route for vehicle {vehicle_id}:\n"
        while not routing.IsEnd(index):
            time_var = time_dimension.CumulVar(index)
            plan_output += (
                f"{manager.IndexToNode(index)}"
                f" Time({solution.Min(time_var)},{solution.Max(time_var)})"
                " -> "
            )
            index = solution.Value(routing.NextVar(index))
        time_var = time_dimension.CumulVar(index)
        plan_output += (
            f"{manager.IndexToNode(index)}"
            f" Time({solution.Min(time_var)},{solution.Max(time_var)})\n"
        )
        plan_output += f"Time of the route: {solution.Min(time_var)}min\n"
        print(plan_output)
        total_time += solution.Min(time_var)
    print(f"Total time of all routes: {total_time}min")


def _resolve_solution(
    manager: pywrapcp.RoutingIndexManager,
    routing: pywrapcp.RoutingModel,
    drivers: list[SolverDriver],
    solution: pywrapcp.Assignment,
    node_info: dict,
    distance_dimension: pywrapcp.RoutingDimension,
    time_dimension: pywrapcp.RoutingDimension,
) -> list[DriverRoute]:
    driver_routes = []
    for i, driver in enumerate(drivers):
        index = routing.Start(i)
        stops = []
        while not routing.IsEnd(index):
            stop_idx = manager.IndexToNode(index)
            if stop_idx in node_info:
                order_id, stop_type = node_info[stop_idx]
                stop_point = StopPoint(
                    order_id=order_id,
                    stop_type=stop_type,
                    cumulative_distance_m=solution.Value(
                        distance_dimension.CumulVar(index)
                    ),
                    eta_sec=solution.Min(time_dimension.CumulVar(index)),
                )
                stops.append(stop_point)
            index = solution.Value(routing.NextVar(index))
        driver_routes.append(
            DriverRoute(
                driver_id=driver.driver_id,
                stops=stops,
                distance_m=solution.Value(distance_dimension.CumulVar(index)),
            )
        )
    return driver_routes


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

    def time_callback(from_index: int, to_index: int) -> int:
        from_node = manager.IndexToNode(from_index)
        to_node = manager.IndexToNode(to_index)
        duration_sec = data["duration_matrix"][from_node][to_node]
        return (
            duration_sec + SERVICE_TIME_SECONDS
            if from_node in node_info
            else duration_sec
        )

    routing = pywrapcp.RoutingModel(manager)

    transit_callback_index = routing.RegisterTransitCallback(distance_callback)
    routing.SetArcCostEvaluatorOfAllVehicles(transit_callback_index)

    dimension_name = "Distance"
    routing.AddDimension(
        transit_callback_index,
        0,
        300000,
        True,
        dimension_name,
    )

    distance_dimension = routing.GetDimensionOrDie(dimension_name)

    transit_callback_time = routing.RegisterTransitCallback(time_callback)

    time = "Time"
    routing.AddDimension(
        transit_callback_time,
        FULL_DAY_SECONDS,
        FULL_DAY_SECONDS,
        False,
        time,
    )
    time_dimension = routing.GetDimensionOrDie(time)

    for order, request in zip(orders, data["pickups_deliveries"], strict=True):
        pickup_index = manager.NodeToIndex(request[0])
        delivery_index = manager.NodeToIndex(request[1])
        routing.AddPickupAndDelivery(pickup_index, delivery_index)
        time_dimension.CumulVar(pickup_index).SetRange(
            max(0, order.start_sec - EARLIEST_PICKUP_DELTA_SECONDS), order.end_sec
        )
        time_dimension.CumulVar(delivery_index).SetRange(order.start_sec, order.end_sec)
        routing.solver().Add(
            routing.VehicleVar(pickup_index) == routing.VehicleVar(delivery_index)
        )
        routing.solver().Add(
            time_dimension.CumulVar(pickup_index)
            <= time_dimension.CumulVar(delivery_index)
        )
        routing.AddVariableMaximizedByFinalizer(time_dimension.CumulVar(pickup_index))

    for vehicle_id in range(data["num_vehicles"]):
        routing.AddVariableMaximizedByFinalizer(
            time_dimension.CumulVar(routing.Start(vehicle_id))
        )
        routing.AddVariableMinimizedByFinalizer(
            time_dimension.CumulVar(routing.End(vehicle_id))
        )

    search_parameters = pywrapcp.DefaultRoutingSearchParameters()
    search_parameters.first_solution_strategy = (
        routing_enums_pb2.FirstSolutionStrategy.LOCAL_CHEAPEST_INSERTION
    )
    search_parameters.local_search_metaheuristic = (
        routing_enums_pb2.LocalSearchMetaheuristic.GUIDED_LOCAL_SEARCH
    )
    search_parameters.time_limit.seconds = 10
    search_parameters.log_search = True  # REMOVE LATER: logging

    solution = routing.SolveWithParameters(search_parameters)

    if solution:
        print_solution(data, manager, routing, solution)  # REMOVE LATER: logging
        return _resolve_solution(
            manager,
            routing,
            drivers,
            solution,
            node_info,
            distance_dimension,
            time_dimension,
        )
    logger.error(
        "Could not solve route for %d drivers with %d orders", len(drivers), len(orders)
    )
    return None
