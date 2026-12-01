"""Release-gate smoke paths (high-traffic flows). Must pass with no upstream changes."""

from breakfix.packs.tau_airline.stack import make_stack

BOOK = {
    "user_id": "aarav_brown_5556",
    "origin": "JFK",
    "destination": "SEA",
    "flight_type": "one_way",
    "cabin": "economy",
    "flights": [{"flight_number": "HAT069", "date": "2024-05-20"}],
    "passengers": [{"first_name": "Aarav", "last_name": "Brown", "dob": "1990-04-05"}],
    "payment_methods": [{"payment_id": "credit_card_3029145", "amount": 0}],
    "total_baggages": 0,
    "nonfree_baggages": 0,
    "insurance": "no",
}


async def test_health_and_tool_catalog():
    async with make_stack() as s:
        assert (await s.gateway.get("/api/health")).status_code == 200
        tools = (await s.gateway.get("/api/tools")).json()["tools"]
        assert "book_reservation" in tools and "cancel_reservation" in tools


async def test_search_direct_flights():
    async with make_stack() as s:
        r = await s.gateway.get(
            "/api/flights/search",
            params={"origin": "JFK", "destination": "SFO", "date": "2024-05-24"},
        )
        assert r.status_code == 200
        assert r.json() and all(f["prices"]["economy"] > 0 for f in r.json())


async def test_quote_and_book_one_way():
    async with make_stack() as s:
        found = (
            await s.gateway.get(
                "/api/flights/search",
                params={"origin": "JFK", "destination": "SEA", "date": "2024-05-20"},
            )
        ).json()
        flight = next(f for f in found if f["flight_number"] == "HAT069")
        book = {
            **BOOK,
            "payment_methods": [
                {"payment_id": "credit_card_3029145", "amount": flight["prices"]["economy"]}
            ],
        }
        r = await s.tool("book_reservation", **book)
        assert r.status_code == 200, r.text
        assert r.json()["result"]["reservation_id"] == "HATHAT"


async def test_add_bags_within_allowance():
    async with make_stack() as s:
        allowance = (await s.gateway.get("/api/reservations/YAX4DR/baggage-allowance")).json()
        assert allowance["free_bags_per_passenger"] == 3  # gold member, economy
        r = await s.tool(
            "update_reservation_baggages",
            reservation_id="YAX4DR",
            total_baggages=2,
            nonfree_baggages=0,
            payment_id="credit_card_4938634",
        )
        assert r.status_code == 200, r.text


async def test_cancellation_facts():
    async with make_stack() as s:
        recent = (await s.gateway.get("/api/reservations/R37DI8/cancellation-eligibility")).json()
        old = (await s.gateway.get("/api/reservations/EHGLP3/cancellation-eligibility")).json()
        assert recent["within_24h"] is True
        assert old["within_24h"] is False


async def test_cancel_reservation_refunds_payments():
    async with make_stack() as s:
        r = await s.tool("cancel_reservation", reservation_id="EHGLP3")
        assert r.status_code == 200, r.text
        res = r.json()["result"]
        assert res["status"] == "cancelled"
        assert sum(p["amount"] for p in res["payment_history"]) == 0


async def test_unknown_reservation_is_a_tool_error():
    async with make_stack() as s:
        r = await s.tool("get_reservation_details", reservation_id="NOPE00")
        assert r.status_code == 400
        assert "not found" in r.json()["error"]
