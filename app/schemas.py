from typing import Annotated

from pydantic import AwareDatetime, BaseModel, EmailStr, Field, StringConstraints, model_validator

from . import config

Name = Annotated[str, StringConstraints(strip_whitespace=True, min_length=1, max_length=200)]
Description = Annotated[str, StringConstraints(strip_whitespace=True, min_length=1, max_length=5000)]
Id = Annotated[int, Field(gt=0, le=2**62)]
Price = Annotated[int, Field(ge=0, le=10_000_000)]  # minor units, e.g. paise


class Credentials(BaseModel):
    email: EmailStr
    password: str = Field(min_length=8, max_length=128)


class GenreIn(BaseModel):
    name: Name


class MovieIn(BaseModel):
    title: Name
    description: Description
    duration_minutes: int = Field(ge=1, le=600)
    genre_ids: list[Id] = Field(min_length=1)


class Patch(BaseModel):
    """Fields may be omitted, but not explicitly set to null."""

    @model_validator(mode="after")
    def no_nulls(self):
        if any(getattr(self, name) is None for name in self.model_fields_set):
            raise ValueError("fields cannot be null")
        return self


class MoviePatch(Patch):
    title: Name | None = None
    description: Description | None = None
    duration_minutes: int | None = Field(None, ge=1, le=600)
    genre_ids: list[Id] | None = Field(None, min_length=1)


class AuditoriumIn(BaseModel):
    name: Name
    rows: int = Field(ge=1, le=26)
    seats_per_row: int = Field(ge=1, le=50)


class ShowtimeIn(BaseModel):
    movie_id: Id
    auditorium_id: Id
    starts_at: AwareDatetime
    price_minor: Price


class ShowtimePatch(Patch):
    auditorium_id: Id | None = None
    starts_at: AwareDatetime | None = None
    price_minor: Price | None = None


class ReservationIn(BaseModel):
    showtime_id: Id
    seat_ids: list[Id] = Field(min_length=1, max_length=config.MAX_SEATS_PER_RESERVATION)

    @model_validator(mode="after")
    def unique_seats(self):
        if len(set(self.seat_ids)) != len(self.seat_ids):
            raise ValueError("seat_ids must not contain duplicates")
        return self
