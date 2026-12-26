import logging
from dataclasses import dataclass
from time import perf_counter
from typing import Literal

from ortools.constraint_solver import pywrapcp, routing_enums_pb2

logger = logging.getLogger(__name__)

SERVICE_TIME_SECONDS = 180
FULL_DAY_SECONDS = 86400
EARLIEST_PICKUP_DELTA_SECONDS = 5400
DROP_PENALTY = 1000000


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


@dataclass(frozen=True)
class SolverSolution:
    routes: list[DriverRoute]
    dropped_order_ids: list[int]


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


def _resolve_solution(
    manager: pywrapcp.RoutingIndexManager,
    routing: pywrapcp.RoutingModel,
    drivers: list[SolverDriver],
    solution: pywrapcp.Assignment,
    node_info: dict,
    distance_dimension: pywrapcp.RoutingDimension,
    time_dimension: pywrapcp.RoutingDimension,
) -> tuple[list[DriverRoute], list[int]]:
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

    dropped_order_ids = []
    for index in range(routing.Size()):
        if routing.IsStart(index) or routing.IsEnd(index):
            continue
        if solution.Value(routing.NextVar(index)) == index:
            order_id, _ = node_info[manager.IndexToNode(index)]
            if order_id not in dropped_order_ids:
                dropped_order_ids.append(order_id)
    return driver_routes, dropped_order_ids


def solve(
    drivers: list[SolverDriver],
    orders: list[SolverOrder],
    raw_matrices: tuple[list[list[float]], list[list[float]]],
) -> SolverSolution | None:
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
        routing.AddDisjunction([pickup_index], DROP_PENALTY)
        routing.AddDisjunction([delivery_index], DROP_PENALTY)

    for vehicle_id in range(data["num_vehicles"]):
        routing.AddVariableMinimizedByFinalizer(
            time_dimension.CumulVar(routing.End(vehicle_id))
        )
        routing.AddVariableMaximizedByFinalizer(
            time_dimension.CumulVar(routing.Start(vehicle_id))
        )

    search_parameters = pywrapcp.DefaultRoutingSearchParameters()
    search_parameters.first_solution_strategy = (
        routing_enums_pb2.FirstSolutionStrategy.LOCAL_CHEAPEST_INSERTION
    )
    search_parameters.local_search_metaheuristic = (
        routing_enums_pb2.LocalSearchMetaheuristic.GUIDED_LOCAL_SEARCH
    )
    search_parameters.time_limit.seconds = 10

    best_cost: int | None = None

    def search_callback():
        nonlocal best_cost
        curr_cost = routing.CostVar().Value()
        if best_cost is not None and curr_cost < best_cost:
            logger.debug(
                "    Optimized by: %8d | %8d -> %8d",
                best_cost - curr_cost,
                best_cost,
                curr_cost,
            )
            best_cost = curr_cost
        elif best_cost is None:
            logger.debug("Initial solution: -------- | -------- -> %8d", curr_cost)
            best_cost = curr_cost

    routing.AddAtSolutionCallback(search_callback)

    start_time = perf_counter()
    solution = routing.SolveWithParameters(search_parameters)
    elapsed_time_sec = perf_counter() - start_time

    if solution:
        routes, dropped_ids = _resolve_solution(
            manager,
            routing,
            drivers,
            solution,
            node_info,
            distance_dimension,
            time_dimension,
        )

        total_distance = 0
        for route in routes:
            total_distance += route.distance_m

        if not dropped_ids:
            logger.info(
                "Found optimal routing plan for %d drivers with %d orders: %.2f km. Elapsed time: %.2f s",
                len(routes),
                len(orders) - len(dropped_ids),
                total_distance / 1000,
                elapsed_time_sec,
            )
        else:
            dropped_ids_str = ", ".join([str(dropped_id_int) for dropped_id_int in dropped_ids])
            logger.warning(
                "Found possible routing plan for %d drivers with %d orders (dropped %d: %s): %.2f km. Elapsed time: %.2f s",
                len(routes),
                len(orders) - len(dropped_ids),
                len(dropped_ids),
                dropped_ids_str,
                total_distance / 1000,
                elapsed_time_sec,
            )
        return SolverSolution(routes=routes, dropped_order_ids=dropped_ids)
    logger.error(
        "Could not solve route for %d drivers with %d orders", len(drivers), len(orders)
    )
    return None
