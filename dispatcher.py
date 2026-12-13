import logging
from datetime import datetime, timedelta

from sqlalchemy import select

import config
from database import AsyncSessionLocal
from models import Driver, Order, OrderStatus, Shop
from solver import SolverDriver, SolverOrder

logger = logging.getLogger(__name__)

# ADD TO MAIN FUNCTION START
_day_start = datetime.now(config.SHOP_TIMEZONE).replace(
    hour=0, minute=0, second=0, microsecond=0
)


async def _get_and_build_orders_drivers(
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
        
        driver_rows, order_shop_rows = drivers_result.scalars().all(), orders_shops_result.all()
    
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
                logger.error("Order %d skipped: invalid time window!", order.order_id)

    return drivers, orders
