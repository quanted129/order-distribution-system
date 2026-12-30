from pydantic import BaseModel, Field


class ParsedOrder(BaseModel):
    shop_name: str | None = Field(default=None, description="Name of the shop.")
    time_interval: str | None = Field(
        default=None,
        description="The requested delivery time interval, e.g., '14:00-16:00'.",
    )
    address: str | None = Field(default=None, description="The full delivery address.")
    driver_details: str | None = Field(
        default=None, description="Any specific instructions for the driver."
    )
    order_contents: str | None = Field(
        default=None, description="What is being delivered."
    )
    payment_status: str | None = Field(
        default=None,
        description="Payment status, e.g., 'Оплачено', 'К оплате: нал 50р', etc.",
    )
    latitude: float | None = Field(
        default=None,
        description="Latitude coordinate in case an address is unavailable.",
    )
    longitude: float | None = Field(
        default=None,
        description="Longitude coordinate in case an address is unavailable.",
    )
    is_accepted: bool = Field(
        default=False, description="Parser's confirmation on order validity."
    )
    warnings: list[str] = Field(
        default_factory=list, description="Reason(s) for ignoring order."
    )
