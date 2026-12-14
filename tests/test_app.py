"""Regression checks using synthetic stations and a private temporary database."""

import io
import os
import tempfile
import unittest
from html.parser import HTMLParser
from pathlib import Path
from unittest.mock import patch
from urllib.parse import urljoin
from uuid import uuid4

from PIL import Image

TEST_DIR = tempfile.TemporaryDirectory()
os.environ.update(
    DATA_DIR=TEST_DIR.name,
    APP_ENV="test",
    RENDER="false",
    JWT_SECRET_KEY="isolated-test-key-only-0123456789abcdef",
    TRUST_PROXY="0",
)

from app import ROOT, UPLOAD_DIR, app, connect_db, limiter

PASSWORD = "synthetic-password-for-tests"


class PageAssets(HTMLParser):
    def __init__(self):
        super().__init__()
        self.paths = []
        self.viewport = set()

    def handle_starttag(self, tag, attrs):
        if tag == "meta" and dict(attrs).get("name") == "viewport":
            self.viewport.update(item.strip() for item in dict(attrs)["content"].split(","))
        if tag in ("link", "script", "img"):
            path = dict(attrs).get("href" if tag == "link" else "src")
            if path:
                self.paths.append(path)


def csrf(client):
    return {"X-CSRF-TOKEN": client.get_cookie("csrf_access_token").value}


def sample_image():
    file = io.BytesIO()
    Image.new("RGB", (48, 32), "#ff7733").save(file, "PNG")
    file.seek(0)
    return file


class FireSenseTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.citizen = app.test_client()
        cls.station = app.test_client()
        cls.other = app.test_client()
        for client, name, lat in ((cls.station, "Station One", 19), (cls.other, "Station Two", 26)):
            response = client.post("/api/auth/register", json={
                "name": name, "lat": lat, "lng": 77, "password": PASSWORD,
            })
            if response.status_code != 201:
                raise AssertionError(response.get_json())
            login = client.post("/api/auth/login", json={"name": name, "password": PASSWORD})
            if login.status_code != 200:
                raise AssertionError(login.get_json())

    def setUp(self):
        limiter.reset()
        self.key = str(uuid4())

    def submit(self, **values):
        return self.citizen.post("/api/reports", data={
            "lat": "19", "lng": "77", "client_request_id": self.key, **values,
        })

    def test_pages_and_station_signup(self):
        for route in ("/", "/login", "/register", "/api/health", "/static/js/app.js", "/static/css/style.css", "/favicon.ico"):
            with self.citizen.get(route) as response:
                self.assertEqual(response.status_code, 200)
        for legacy_html in ("/index.html", "/login.html", "/register.html", "/dashboard.html"):
            self.assertEqual(self.citizen.get(legacy_html).status_code, 302)
        self.assertEqual(self.citizen.get("/dashboard").status_code, 302)
        with self.station.get("/dashboard") as response:
            self.assertEqual(response.status_code, 200)
        response = self.citizen.post("/api/auth/register", json={
            "name": "station one", "lat": 19, "lng": 77, "password": PASSWORD,
        })
        self.assertEqual(response.status_code, 409)
        self.assertEqual(self.citizen.get("/api/auth/me").status_code, 401)
        self.assertEqual(self.station.get("/api/auth/me").json["name"], "Station One")
        self.assertEqual(self.citizen.get("/api/offices/nearest?lat=NaN&lng=0").status_code, 400)

    def test_repeated_submissions_create_one_report(self):
        first = self.submit()
        second = self.submit()
        self.assertEqual(first.status_code, 201)
        self.assertEqual(second.status_code, 200)
        self.assertEqual(first.json["office_name"], "Station One")
        self.assertEqual(first.json["report_id"], second.json["report_id"])

    def test_page_assets_from_flask_and_nested_static_preview(self):
        for page in ("index", "login", "register", "dashboard"):
            route = "/" if page == "index" else f"/{page}"
            parser = PageAssets()
            with self.station.get(route) as response:
                self.assertEqual(response.status_code, 200)
                parser.feed(response.get_data(as_text=True))
            self.assertIn("css/style.css", parser.paths)
            self.assertIn("js/common.js", parser.paths)
            self.assertIn("js/theme.js", parser.paths)
            self.assertIn("manifest.json", parser.paths)
            self.assertIn("icons/icon-192.png", parser.paths)
            self.assertTrue({"width=device-width", "viewport-fit=cover"} <= parser.viewport)
            for path in parser.paths:
                with self.subTest(page=page, path=path):
                    preview = urljoin(f"/FireSense/static/{page}.html", path)
                    self.assertTrue(preview.startswith("/FireSense/static/"))
                    file = ROOT / preview.removeprefix("/FireSense/")
                    self.assertTrue(file.is_file())
                    with self.station.get(urljoin(route, path)) as resource:
                        self.assertEqual(resource.status_code, 200)
                        self.assertEqual(resource.data, file.read_bytes())
                        if path.endswith(".css"):
                            self.assertEqual(resource.mimetype, "text/css")
        for path in ("/static/manifest.json", "/icons/ui.svg", "/icons/city.svg"):
            with self.citizen.get(path) as response:
                self.assertEqual(response.status_code, 200)
        for path in ("/data/database.db", "/app.py", "/static/index.html", "/css/../index.html"):
            self.assertEqual(self.citizen.get(path).status_code, 404)

    def test_installed_app_can_rotate(self):
        with self.citizen.get("/manifest.json") as response:
            self.assertEqual(response.status_code, 200)
            self.assertEqual(response.get_json(force=True).get("orientation", "any"), "any")

    def test_location_and_station_routing(self):
        self.assertEqual(self.submit(lat="").status_code, 400)
        self.assertEqual(self.submit(lng="181").status_code, 400)
        self.assertEqual(self.submit(citizen_phone="abc").status_code, 400)
        report = self.submit(lat="26.001", lng="77.001")
        self.assertEqual(report.status_code, 201)
        self.assertEqual(report.json["office_name"], "Station Two")
        self.assertLess(report.json["distance_km"], 1)
        self.assertIn(report.json["report_id"], [r["id"] for r in self.other.get("/api/reports").json])
        self.assertNotIn(report.json["report_id"], [r["id"] for r in self.station.get("/api/reports").json])

    def test_media_validation_and_privacy(self):
        failed = self.citizen.post("/api/analyze-media", data={"image": (io.BytesIO(b"text"), "photo.png")})
        self.assertEqual(failed.status_code, 422)
        photo = self.submit(image=(sample_image(), "incident.png"))
        self.assertEqual(photo.status_code, 201)
        report = photo.json["report_id"]
        entry = next(r for r in self.station.get("/api/reports").json if r["id"] == report)
        self.assertIsInstance(entry["analysis"]["flagged"], bool)
        self.assertEqual(entry["analysis"]["samples"], 1)
        media = f"/api/reports/{report}/media/image"
        self.assertEqual(self.citizen.get(media).status_code, 401)
        self.assertEqual(self.other.get(media).status_code, 404)
        with self.station.get(media) as response:
            self.assertEqual(response.status_code, 200)
            self.assertTrue(response.data.startswith(b"\xff\xd8"))
            self.assertIn("no-store", response.headers["Cache-Control"])
        with connect_db() as conn:
            name = conn.execute("SELECT image_path FROM reports WHERE id=?", (report,)).fetchone()[0]
        self.assertTrue((UPLOAD_DIR / name).exists())
        self.assertEqual(self.citizen.get(f"/static/uploads/{name}").status_code, 404)
        deleted = self.station.delete(f"/api/reports/{report}", headers=csrf(self.station))
        self.assertEqual(deleted.status_code, 204)
        self.assertFalse((UPLOAD_DIR / name).exists())

    def test_report_edits_require_ownership_and_csrf(self):
        report = self.submit().json["report_id"]
        path = f"/api/reports/{report}"
        response = self.station.patch(f"{path}/status", json={"status": "Resolved"})
        self.assertEqual(response.status_code, 401)
        for field, value in (("status", "Resolved"), ("notes", "Synthetic note"), ("priority", "High")):
            response = self.other.patch(f"{path}/{field}", json={field: value}, headers=csrf(self.other))
            self.assertEqual(response.status_code, 404)
        self.assertEqual(self.other.delete(path, headers=csrf(self.other)).status_code, 404)
        self.assertEqual(len(self.station.get(f"{path}/history").json), 1)
        response = self.station.patch(f"{path}/status", json={"status": "Dispatched"}, headers=csrf(self.station))
        self.assertEqual(response.status_code, 200)
        self.assertEqual([entry["status"] for entry in self.station.get(f"{path}/history").json],
                         ["Pending", "Dispatched"])
        updated = self.station.patch(f"{path}/priority", json={"priority": "High"}, headers=csrf(self.station))
        self.assertEqual(updated.status_code, 200)
        self.assertIn(report, [row["id"] for row in self.station.get("/api/reports?priority=High").json])
        self.assertNotIn(report, [row["id"] for row in self.other.get("/api/reports").json])
        with self.station.get("/api/reports/export-pdf") as pdf:
            self.assertTrue(pdf.data.startswith(b"%PDF-"))

    def fresh_report(self, lat, lng="77", **data):
        self.key = str(uuid4())
        response = self.submit(lat=str(lat), lng=lng, **data)
        self.assertEqual(response.status_code, 201, response.json)
        return response.json['report_id']

    def station_reports(self):
        return {r["id"]: r for r in self.station.get("/api/reports").json}

    def test_grouping_uses_first_pin_and_preserves_each_report(self):
        a = self.fresh_report(18.5, citizen_name="First")
        b = self.fresh_report(18.5005, citizen_name="Second")
        c = self.fresh_report(18.501)
        rows = self.station_reports()
        self.assertEqual(rows[a]["incident_id"], rows[b]["incident_id"])
        self.assertNotEqual(rows[b]["incident_id"], rows[c]["incident_id"])
        self.assertEqual([rows[a]["citizen_name"], rows[b]["citizen_name"]], ["First", "Second"])
        path = f"/api/reports/{a}/assessment"
        review = dict(assessed_size="Small", growth="Increasing", crew_required=8, crew_assigned=6)
        self.assertEqual(self.other.patch(path, json=review, headers=csrf(self.other)).status_code, 404)
        bad = dict(review, crew_assigned=-2)
        self.assertEqual(self.station.patch(path, json=bad, headers=csrf(self.station)).status_code, 400)
        self.assertEqual(self.station.patch(path, json=review, headers=csrf(self.station)).status_code, 200)
        self.assertEqual(self.station_reports()[b]["crew_required"], 8)
        separate = f"/api/reports/{b}/separate"
        self.assertEqual(self.other.post(separate, headers=csrf(self.other)).status_code, 404)
        self.assertEqual(self.station.post(separate, headers=csrf(self.station)).status_code, 200)
        rows = self.station_reports()
        self.assertNotEqual(rows[a]["incident_id"], rows[b]["incident_id"])
        self.assertIsNone(rows[b]["crew_required"])
        self.assertEqual(rows[a]["crew_required"], 8)

    def test_closed_or_old_incidents_are_not_reused(self):
        a = self.fresh_report(18.7)
        self.station.patch(f"/api/reports/{a}/status", json={"status": "Resolved"}, headers=csrf(self.station))
        b = self.fresh_report(18.7)
        with connect_db() as conn:
            conn.execute("UPDATE reports SET submitted_at='2020-01-01T00:00:00+00:00' WHERE id=?", (b,))
        c = self.fresh_report(18.7)
        rows = self.station_reports()
        self.assertEqual(len({rows[key]["incident_id"] for key in [a,b,c]}), 3)

    def test_stream_and_revisions_are_station_specific(self):
        self.assertEqual(self.citizen.get("/api/reports/events").status_code, 401)
        initial = self.station.get("/api/reports/latest").json["version"]
        other = self.other.get("/api/reports/latest").json["version"]
        self.fresh_report(18.6)
        with self.station.get("/api/reports/events", buffered=False) as response:
            self.assertEqual(response.mimetype, "text/event-stream")
            stream = iter(response.response)
            self.assertIn(b"retry:", next(stream))
            self.assertEqual(next(stream), f"data: {initial+1}\n\n".encode())
        self.assertEqual(self.other.get("/api/reports/latest").json["version"], other)

    def test_route_comparison_chooses_shorter_distance(self):
        report = self.fresh_report(19.2)
        path = f"/api/reports/{report}/directions"
        with patch.dict(os.environ, {"GOOGLE_ROUTES_API_KEY": ""}):
            self.assertEqual(self.station.post(path, headers=csrf(self.station)).status_code, 503)
        with patch.dict(os.environ, {"GOOGLE_ROUTES_API_KEY": "test-only"}), patch("app.urlopen") as call:
            call.return_value.__enter__.return_value = io.BytesIO(
                b'{"routes":[{"distanceMeters":520,"duration":"20s","legs":[]},'
                b'{"distanceMeters":440,"duration":"30s","legs":[]}]}')
            self.assertEqual(self.other.post(path, headers=csrf(self.other)).status_code, 404)
            call.assert_not_called()
            response = self.station.post(path, headers=csrf(self.station))
            self.assertEqual(response.json["meters"], 440)
            self.assertIn(b"SHORTER_DISTANCE", call.call_args.args[0].data)

    def test_model_failure_does_not_block_reporting(self):
        with patch("vision.inference.analyze", side_effect=RuntimeError("test model error")):
            with self.assertLogs(app.logger, level="ERROR"):
                report = self.fresh_report(18.4, image=(sample_image(), "photo.png"))
        self.assertIsNone(self.station_reports()[report]["analysis"])

    def test_resource_plan_preview_save_group_and_split(self):
        plan = dict(water="Confirmed", flow_lpm=101, duration_min=11, tank_l=611,
                    points=3, units_per_point=2, extinguisher_type="Station test", minimum_trucks=1)
        expected = dict(base_l=1111, reserve_l=112, total_l=1223, tank_loads=3, trucks=3, extinguishers=6)
        endpoint = "/api/resources/preview"
        self.assertEqual(self.citizen.post(endpoint, json=plan).status_code, 401)
        self.assertEqual(self.station.post(endpoint, json=plan).status_code, 401)
        self.assertEqual(self.station.post(endpoint, headers=csrf(self.station), json=plan).json, expected)
        first = self.fresh_report(17.7)
        path = f"/api/reports/{first}/assessment"
        payload = dict(incident_id=first, resource_plan=plan)
        self.assertEqual(self.other.patch(path, headers=csrf(self.other), json=payload).status_code, 404)
        self.assertEqual(self.station.patch(path, headers=csrf(self.station), json=payload).status_code, 200)
        second = self.fresh_report(17.7002)
        self.assertEqual(self.station_reports()[second]["resource_totals"], expected)
        self.assertEqual(self.station_reports()[second]["resource_plan"], plan)
        self.station.post(f"/api/reports/{second}/separate", headers=csrf(self.station))
        rows = self.station_reports()
        self.assertIsNone(rows[second]["resource_totals"]["trucks"])
        self.assertEqual(rows[first]["resource_totals"], expected)
        self.assertEqual(self.station.patch(f"/api/reports/{second}/assessment", headers=csrf(self.station),
                                            json=payload).status_code, 409)

    def test_resource_limits_pending_excluded_and_rounding(self):
        def preview(**data):
            return self.station.post("/api/resources/preview", headers=csrf(self.station), json=data)

        self.assertTrue(all(v is None for v in preview().json.values()))
        self.assertIsNone(preview(water="Confirmed", flow_lpm=10, duration_min=2).json["trucks"])
        exact = preview(water="Confirmed", flow_lpm=200, duration_min=5, tank_l=1100, minimum_trucks=2)
        self.assertEqual(exact.json["total_l"], 1100)
        self.assertEqual(exact.json["tank_loads"], 1)
        self.assertEqual(exact.json["trucks"], 2)
        excluded = preview(water="Excluded", minimum_trucks=0, points=1, units_per_point=1)
        self.assertEqual(excluded.json["extinguishers"], 1)
        self.assertEqual(excluded.json["trucks"], 0)
        self.assertIsNone(excluded.json["total_l"])
        self.assertEqual(preview(points=0).json["extinguishers"], 0)
        for bad in (dict(water="Excluded", flow_lpm=30), dict(tank_l=4), dict(water="Confirmed", tank_l=0),
                    dict(minimum_trucks=-1), dict(points=True), dict(points=5.5), dict(units_per_point=10000),
                    dict(water="Yes"), dict(extinguisher_type="x"*81)):
            self.assertEqual(preview(**bad).status_code, 400)

    def test_practice_is_private_until_approved(self):
        client = app.test_client()
        data = dict(name="Practice Station", password=PASSWORD, lat=18.2, lng=77)
        with patch("app.DEPLOYED", True):
            result = client.post("/api/auth/register", json=data)
        self.assertTrue(result.json["practice_only"])
        self.assertEqual(client.post("/api/auth/login", json=data).status_code, 200)
        self.assertTrue(client.get("/api/auth/me").json["practice_only"])
        self.assertNotIn(data["name"], [row["name"] for row in self.citizen.get("/api/offices").json])
        self.assertEqual(self.submit(lat=18.2).json["office_name"], "Station One")
        path = "/api/practice-reports"
        form = dict(lat=18.2, lng=77, client_request_id=str(uuid4()))
        self.assertEqual(self.citizen.post(path, data=form).status_code, 401)
        self.assertEqual(client.post(path, data=form).status_code, 401)
        self.assertEqual(self.station.post(path, data=form, headers=csrf(self.station)).status_code, 403)
        practice = client.post(path, data=form, headers=csrf(client))
        self.assertEqual(practice.status_code, 201)
        self.assertEqual(self.citizen.post("/api/reports", data=form).status_code, 409)
        self.assertEqual(len(client.get("/api/reports").json), 1)
        self.assertTrue(client.get("/api/reports").json[0]["practice"])
        self.assertNotIn(practice.json["report_id"], self.station_reports())
        self.assertEqual(client.delete("/api/offices/me", json={"password": PASSWORD},
                                       headers=csrf(client)).status_code, 200)

    def test_heic_and_corrupt_photo_retry(self):
        invalid = self.submit(image=(io.BytesIO(b"broken file"), "x.jpg"))
        self.assertEqual(invalid.status_code, 422)
        picture = io.BytesIO()
        Image.new("RGB", (64, 48), "#886655").save(picture, "HEIF")
        picture.seek(0)
        result = self.submit(image=(picture, "phone.heic"))
        self.assertEqual(result.status_code, 201)
        path = self.station_reports()[result.json["report_id"]]["image_url"]
        with self.station.get(path) as response:
            self.assertEqual(response.mimetype, "image/jpeg")
            self.assertEqual(Image.open(io.BytesIO(response.data)).size, (64, 48))

    def test_frame_outlook_needs_consistent_evidence(self):
        from vision.inference import summarize
        self.assertIsNone(summarize([0.05])['frame_outlook'])
        self.assertFalse(summarize([None, None, 0.1, None, None])['flagged'])
        self.assertIsNone(summarize([0.02, 0.01, 0.03, 0.1, 0.2])['frame_outlook'])
        changing = summarize([0.01, 0.02, 0.03, 0.04, 0.05])
        self.assertEqual(changing['size'], 'Medium')
        self.assertEqual(changing['frame_outlook'], 'May appear larger')

    @classmethod
    def tearDownClass(cls):
        limiter.reset()
        TEST_DIR.cleanup()


if __name__ == "__main__":
    unittest.main()
