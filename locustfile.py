"""Read-heavy browsing workload against the booking HTTP API."""

import os

from locust import HttpUser, between, task
from locust.exception import StopUser


class BookingUser(HttpUser):
    wait_time = between(1, 3)

    def on_start(self):
        email = os.environ.get("LOCUST_EMAIL")
        password = os.environ.get("LOCUST_PASSWORD")
        if not email or not password:
            raise RuntimeError("Set LOCUST_EMAIL and LOCUST_PASSWORD to a seeded account")
        with self.client.post(
            "/api/auth/login",
            json={"email": email, "password": password},
            name="POST /api/auth/login",
            catch_response=True,
        ) as response:
            if response.status_code != 200 or "booking_session" not in self.client.cookies:
                response.failure(f"Login failed: HTTP {response.status_code}")
                raise StopUser()

    @task(4)
    def apartments(self):
        self.client.get("/api/apartments", name="GET /api/apartments")

    @task(2)
    def search(self):
        self.client.get(
            "/api/search",
            params={"date_from": "2027-05-01", "date_to": "2027-05-08"},
            name="GET /api/search",
        )

    @task(1)
    def bookings(self):
        self.client.get("/api/bookings", name="GET /api/bookings")
