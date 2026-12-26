from typing import TypeVar

from fastapi import HTTPException
from sqlalchemy.orm import Session

T = TypeVar("T")


def get_or_404(db: Session, model: type[T], item_id: int, label: str) -> T:
    item = db.get(model, item_id)
    if item is None:
        raise HTTPException(404, f"{label} not found")
    return item


def conflict(message: str) -> HTTPException:
    return HTTPException(409, message)


def bad_request(message: str) -> HTTPException:
    return HTTPException(400, message)
