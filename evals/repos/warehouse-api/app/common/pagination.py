from dataclasses import dataclass
from typing import Annotated

from fastapi import Depends, Query


@dataclass
class Page:
    page: int
    size: int

    @property
    def offset(self) -> int:
        return (self.page - 1) * self.size


def page_params(
    page: Annotated[int, Query(ge=1)] = 1,
    size: Annotated[int, Query(ge=1, le=100)] = 20,
) -> Page:
    return Page(page, size)


Paging = Annotated[Page, Depends(page_params)]
