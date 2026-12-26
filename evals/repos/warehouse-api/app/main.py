from contextlib import asynccontextmanager

from fastapi import FastAPI

from app import models  # noqa: F401  registers the tables
from app.database import Base, engine
from app.routers import categories, products, purchase_orders, reports, sales_orders, stock, suppliers, warehouses


@asynccontextmanager
async def lifespan(_: FastAPI):
    Base.metadata.create_all(engine)
    yield


app = FastAPI(title="Warehouse API", lifespan=lifespan)
for module in (categories, suppliers, products, warehouses, stock, purchase_orders, sales_orders, reports):
    app.include_router(module.router)


@app.get("/health")
def health() -> dict[str, str]:
    return {"status": "ok"}
