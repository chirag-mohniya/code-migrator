# warehouse-api

A small warehouse and inventory API used as a migration test repo (the second one, larger than bookings-api).
FastAPI, SQLAlchemy and PostgreSQL. Set `DATABASE_URL`, then run `uvicorn app.main:app`.

Products have a category and a supplier. Stock is never stored as a number: it is the sum of stock movements per
warehouse. Purchase orders add stock when received, sales orders remove it when shipped, and transfers move it.
