import asyncio
import logging
from datetime import date, datetime, time, timedelta

import httpx
from sqlalchemy import select

from app.core import config
from app.db.database import AsyncSessionLocal
from app.db.models import Driver, Order, OrderStatus, Shop
from app.services.osrm import get_osrm_matrices
from app.services.solver import (
    SolverDriver,
    SolverOrder,
    SolverSolution,
    build_coordinates,
    solve,
)

logger = logging.getLogger(__name__)


async def _get_and_build_drivers_orders(
    day_start: datetime,
) -> tuple[list[SolverDriver], list[SolverOrder]]:
    day_end = day_start + timedelta(days=1)

    async with AsyncSessionLocal() as session:
        query_driver_select = select(Driver).where(Driver.is_active.is_(True))
        drivers_result = await session.execute(query_driver_select)

        query_order_shop_select = (
            select(Order, Shop)
            .join(Shop, Order.shop_id == Shop.shop_id)
            .where(
                Order.status.in_([OrderStatus.PENDING, OrderStatus.ASSIGNED]),
                Order.latitude.is_not(None),
                Order.longitude.is_not(None),
                Order.start_time.is_not(None),
                Order.end_time.is_not(None),
                Order.start_time >= day_start,
                Order.start_time < day_end,
                Order.end_time > day_start,
                Order.end_time <= day_end,
            )
        )
        orders_shops_result = await session.execute(query_order_shop_select)

        driver_rows, order_shop_rows = (
            drivers_result.scalars().all(),
            orders_shops_result.all(),
        )

    drivers = []
    orders = []

    for driver in driver_rows:
        drivers.append(
            SolverDriver(
                driver_id=driver.driver_id, lat=driver.latitude, lon=driver.longitude
            )
        )

    for order, shop in order_shop_rows:
        if (
            order.start_time is not None
            and order.end_time is not None
            and order.latitude is not None
            and order.longitude is not None
        ):
            start_time = order.start_time - day_start
            end_time = order.end_time - day_start
            if start_time < end_time:
                orders.append(
                    SolverOrder(
                        order_id=order.order_id,
                        pickup_lat=shop.latitude,
                        pickup_lon=shop.longitude,
                        delivery_lat=order.latitude,
                        delivery_lon=order.longitude,
                        start_sec=round(start_time.total_seconds()),
                        end_sec=round(end_time.total_seconds()),
                    )
                )
            else:
                logger.warning("Order %d skipped: invalid time window", order.order_id)

    return drivers, orders


async def _save_routes(solution: SolverSolution, day_start: datetime) -> None:
    order_ids = solution.dropped_order_ids.copy()

    for route in solution.routes:
        for stop in route.stops:
            if stop.stop_type == "delivery":
                order_ids.append(stop.order_id)

    if not order_ids:
        logger.info("No orders to be saved")
        return

    async with AsyncSessionLocal() as session:
        select_query = select(Order).where(
            Order.order_id.in_(order_ids),
            Order.status.in_([OrderStatus.PENDING, OrderStatus.ASSIGNED]),
        )
        result = await session.execute(select_query)
        all_orders = result.scalars().all()

        order_by_id = {order.order_id: order for order in all_orders}

        saved_assigned = 0
        saved_dropped = 0
        unsaved_assigned = 0
        unsaved_dropped = 0

        for route in solution.routes:
            for stop in route.stops:
                if stop.stop_type == "delivery":
                    order = order_by_id.get(stop.order_id)
                    if order is None:
                        unsaved_assigned += 1
                        logger.warning(
                            "Order %d was not saved as assigned because its status changed while solving",
                            stop.order_id,
                        )
                    else:
                        saved_assigned += 1
                        order.driver_id = route.driver_id
                        order.status = OrderStatus.ASSIGNED
                        order.eta = day_start + timedelta(seconds=stop.eta_sec)

        for order_id in solution.dropped_order_ids:
            order = order_by_id.get(order_id)
            if order is None:
                unsaved_dropped += 1
                logger.warning(
                    "Order %d was not saved as dropped because its status changed while solving",
                    order_id,
                )
            else:
                saved_dropped += 1
                order.driver_id = None
                order.status = OrderStatus.DROPPED
                order.eta = None

        await session.commit()

        if unsaved_assigned != 0 or unsaved_dropped != 0:
            logger.info(
                "Saved %d/%d orders: %d as ASSIGNED and %d as DROPPED (skipped saving %d assigned and %d dropped orders)",
                saved_assigned + saved_dropped,
                len(order_ids),
                saved_assigned,
                saved_dropped,
                unsaved_assigned,
                unsaved_dropped,
            )
        else:
            logger.info(
                "Saved %d orders: %d as ASSIGNED and %d as DROPPED",
                len(order_ids),
                saved_assigned,
                saved_dropped,
            )


async def dispatch(
    target_date: date | None = None, client: httpx.AsyncClient | None = None
) -> SolverSolution | None:
    if target_date is None:
        day_start = datetime.now(config.SHOP_TIMEZONE).replace(
            hour=0, minute=0, second=0, microsecond=0
        )
    else:
        day_start = datetime.combine(target_date, time.min, tzinfo=config.SHOP_TIMEZONE)

    drivers, orders = await _get_and_build_drivers_orders(day_start)
    if not drivers or not orders:
        if not drivers and not orders:
            logger.warning("No active drivers and routable orders were fetched")
        elif not drivers:
            logger.warning(
                "No active drivers were fetched to assign %d orders to", len(orders)
            )
        elif not orders:
            logger.info(
                "No active orders were fetched to assign to %d drivers", len(drivers)
            )
        return None

    logger.info("Fetched %d active drivers for %d orders", len(drivers), len(orders))

    coords = build_coordinates(drivers, orders)
    matrices = await get_osrm_matrices(coords, client=client)
    if matrices is None:
        logger.debug("Unable to get matrices from osrm")
        return None

    solution = await asyncio.to_thread(solve, drivers, orders, matrices)
    if solution is None:
        logger.debug("Unable to get a solution from solver")
        return None

    await _save_routes(solution, day_start)

    return solution
