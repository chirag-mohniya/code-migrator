from typing import Annotated

from fastapi import APIRouter, Depends
from sqlalchemy import func, select
from sqlalchemy.exc import IntegrityError
from sqlalchemy.orm import Session

from app.common.errors import bad_request, conflict, get_or_404
from app.common.pagination import Paging
from app.database import get_db
from app.models import Category, Product
from app.schemas.catalog import CategoryIn, CategoryOut

router = APIRouter(prefix="/categories", tags=["categories"])
Db = Annotated[Session, Depends(get_db)]


def ancestors(db: Session, category: Category) -> list[int]:
    """Ids from the category up to the top, so a category cannot become its own parent."""
    seen = []
    current = category
    while current is not None and current.id not in seen:
        seen.append(current.id)
        current = db.get(Category, current.parent_id) if current.parent_id else None
    return seen


@router.post("", status_code=201, response_model=CategoryOut)
def create_category(data: CategoryIn, db: Db):
    if data.parent_id is not None:
        get_or_404(db, Category, data.parent_id, "Parent category")
    category = Category(**data.model_dump())
    db.add(category)
    try:
        db.commit()
    except IntegrityError:
        raise conflict(f"Category {data.name} already exists")
    return category


@router.get("", response_model=list[CategoryOut])
def list_categories(db: Db, paging: Paging):
    query = select(Category).order_by(Category.name).offset(paging.offset).limit(paging.size)
    return db.scalars(query).all()


@router.get("/{category_id}", response_model=CategoryOut)
def get_category(category_id: int, db: Db):
    return get_or_404(db, Category, category_id, "Category")


@router.put("/{category_id}/parent", response_model=CategoryOut)
def move_category(category_id: int, parent_id: int | None, db: Db):
    category = get_or_404(db, Category, category_id, "Category")
    if parent_id is not None:
        parent = get_or_404(db, Category, parent_id, "Parent category")
        if category.id in ancestors(db, parent):
            raise bad_request("A category cannot be moved under itself")
    category.parent_id = parent_id
    db.commit()
    return category


@router.delete("/{category_id}", status_code=204)
def delete_category(category_id: int, db: Db):
    category = get_or_404(db, Category, category_id, "Category")
    in_use = db.scalar(select(func.count()).select_from(Product).where(Product.category_id == category.id))
    children = db.scalar(select(func.count()).select_from(Category).where(Category.parent_id == category.id))
    if in_use or children:
        raise conflict("Category still has products or sub-categories")
    db.delete(category)
    db.commit()
