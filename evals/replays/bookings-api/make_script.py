"""Writes script.json: a hand-written migration of bookings-api with two planted mistakes. Not AI output.

Mistake 1 does not compile (a missing import). Mistake 2 compiles but gives long stays no discount until 8 nights.
"""

import json
from pathlib import Path

HERE = Path(__file__).parent
J, SQL = "src/main/java/com/example/bookingsapi/", "src/main/resources/db/migration/V1__create_tables.sql"


def java(*names):
    return [f"{J}{n}.java" for n in names]


MODULES = [
    ("Tables and shared classes",
     ["app/__init__.py", "app/routers/__init__.py", "app/services/__init__.py", "app/database.py", "app/models.py", "app/schemas.py"],
     [SQL, *java("model/Room", "model/Guest", "model/BookingStatus", "model/Booking", "data/RoomRepository", "data/GuestRepository",
                 "data/BookingRepository", "web/ApiException", "web/InvalidInput", "web/Input", "web/ErrorHandler")]),
    ("Pricing", ["app/services/pricing.py"], java("service/Pricing")),
    ("Rooms", ["app/routers/rooms.py"], java("web/RoomController")),
    ("Guests", ["app/routers/guests.py"], java("web/GuestController")),
    ("Bookings", ["app/services/bookings.py", "app/routers/bookings.py"], java("service/BookingService", "web/BookingController")),
    ("Reports and health", ["app/routers/reports.py", "app/main.py"], java("web/ReportController", "web/HealthController")),
]  # fmt: skip


def step(method, path, body=None, **save):
    return {"method": method, "path": path, "body_json": None if body is None else json.dumps(body),
            "save": [{"name": k, "path": v} for k, v in save.items()]}  # fmt: skip


def room(number="101", capacity=2, rate="100.00", name="room", **more):
    return step(
        "POST",
        "/rooms",
        {"number": number, "capacity": capacity, "nightly_rate": rate, **more},
        **{name: "id"},
    )


def guest(email="ana@example.com", name="Ana"):
    return step("POST", "/guests", {"name": name, "email": email}, guest="id")


def book(start, end, guests=1, room="{{room}}", **save):
    body = {"room_id": room, "guest_id": "{{guest}}", "check_in": start, "check_out": end, "guests": guests}
    return step("POST", "/bookings", body, **save)


# 2027-03-01 is a Monday
CHECKS = {
    "create a room and read it back": [room(description="Sea view"), step("GET", "/rooms/{{room}}")],
    "price given as a number": [room(rate=89.5), step("GET", "/rooms/{{room}}")],
    "price without decimals": [room(rate="120"), step("GET", "/rooms/{{room}}")],
    "same room number twice": [room(), room()],
    "room values just outside the limits": [room(capacity=0), room(capacity=11), room(number="12345678901"), room(rate="0"), room(rate="1.999")],
    "several wrong fields at once": [step("POST", "/rooms", {"number": 5, "capacity": "many", "nightly_rate": "free"})],
    "number written as text is accepted": [room(capacity="3")],
    "unknown fields are ignored": [room(colour="blue")],
    "rooms are sorted and paged": [room("30"), room("10"), room("20"), step("GET", "/rooms?size=2"), step("GET", "/rooms?size=2&page=2"), step("GET", "/rooms?size=101")],
    "rooms by capacity": [room("1", 1), room("2", 2), room("4", 4), step("GET", "/rooms?min_capacity=2")],
    "change only the price": [room(description="Old"), step("PATCH", "/rooms/{{room}}", {"nightly_rate": "150.5"}), step("GET", "/rooms/{{room}}")],
    "null clears the description": [room(description="Old"), step("PATCH", "/rooms/{{room}}", {"description": None}), step("GET", "/rooms/{{room}}")],
    "price cannot be null": [room(), step("PATCH", "/rooms/{{room}}", {"nightly_rate": None})],
    "delete a room": [room(), step("DELETE", "/rooms/{{room}}"), step("GET", "/rooms/{{room}}")],
    "room with a booking cannot be deleted": [room(), guest(), book("2027-03-01", "2027-03-02"), step("DELETE", "/rooms/{{room}}")],
    "guest name is trimmed and email lowered": [guest("ANA@Example.com", "  Ana "), step("GET", "/guests/{{guest}}"), guest("ana@example.com")],
    "bad email": [guest("ana@example"), guest("a b@example.com"), guest("")],
    "weekday stay": [room(), guest(), book("2027-03-01", "2027-03-04", 2, booking="id"), step("GET", "/bookings/{{booking}}")],
    "weekend nights cost more": [room(rate="99.99"), guest(), book("2027-03-04", "2027-03-08")],
    "six nights have no discount": [room(), guest(), book("2027-03-01", "2027-03-07")],
    "seven nights get the discount": [room(rate="33.33"), guest(), book("2027-03-01", "2027-03-08")],
    "eight nights get the discount": [room(), guest(), book("2027-03-01", "2027-03-09")],
    "longest stay": [room(), guest(), book("2027-03-01", "2027-03-31"), book("2027-04-01", "2027-05-02")],
    "check-out must be later": [room(), guest(), book("2027-03-02", "2027-03-02"), book("2027-03-02", "2027-03-01")],
    "too many guests": [room(), guest(), book("2027-03-01", "2027-03-02", 3)],
    "overlap is refused, back to back is fine": [room(), guest(), book("2027-03-01", "2027-03-03"), book("2027-03-02", "2027-03-04"), book("2027-03-03", "2027-03-04")],
    "cancel frees the dates, only once": [room(), guest(), book("2027-03-01", "2027-03-03", booking="id"), step("POST", "/bookings/{{booking}}/cancel"),
                                          step("POST", "/bookings/{{booking}}/cancel"), book("2027-03-01", "2027-03-03")],
    "bookings are sorted and filtered": [room("1"), room("2", name="other"), guest(), book("2027-03-05", "2027-03-06", first="id"), book("2027-03-01", "2027-03-02", room="{{other}}"),
                                         step("POST", "/bookings/{{first}}/cancel"), step("GET", "/bookings"), step("GET", "/bookings?status=confirmed"),
                                         step("GET", "/bookings?room_id={{other}}"), step("GET", "/bookings?status=lost")],
    "revenue leaves out cancelled bookings": [room("2"), room("1", name="other"), guest(), book("2027-03-01", "2027-03-03"), book("2027-03-05", "2027-03-06", gone="id"),
                                              book("2027-03-01", "2027-03-02", room="{{other}}"), step("POST", "/bookings/{{gone}}/cancel"), step("GET", "/reports/revenue")],
    "wrong method": [step("PUT", "/rooms", {})],
}  # fmt: skip

pricing = (HERE / "correct" / f"{J}service/Pricing.java").read_text()
guests = (HERE / "correct" / f"{J}web/GuestController.java").read_text()
wrong_price = pricing.replace(">= 7", "> 7")
wrong_guests = guests.replace("import java.util.Locale;\n", "")
assert wrong_price != pricing and wrong_guests != guests

script = {
    "write checks": [{"checks": [{"name": n, "steps": s} for n, s in CHECKS.items()]}],
    "plan": [{
        "modules": [{"name": n, "source_paths": s, "target_paths": t} for n, s, t in MODULES],
        "libraries": [{"from": "FastAPI", "to": "Spring Web MVC"}, {"from": "SQLAlchemy", "to": "Spring Data JPA, with Flyway for tables"},
                      {"from": "Pydantic", "to": "Validation written for this API"}],
        "not_needed": [],
        "risks": ["Existing databases: Flyway creates the tables on an empty database. To reuse the current one, set a Flyway baseline first."],
    }],
    **{f"translate: {n}": [{"from": "correct", "paths": t}] for n, _, t in MODULES},
    "repair build: Guests": [{"from": "correct", "paths": java("web/GuestController")}],
    "repair behaviour 1": [{"from": "correct", "paths": java("service/Pricing")}],
}  # fmt: skip
script["translate: Pricing"] = [{"files": [{"path": java("service/Pricing")[0], "content": wrong_price}]}]
script["translate: Guests"] = [
    {"problem": "it was cut off because it was too long"},
    {"files": [{"path": java("web/GuestController")[0], "content": wrong_guests}]},
]
(HERE / "script.json").write_text(json.dumps(script, indent=1))
