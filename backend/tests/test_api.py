"""Fixed-fixture unit and integration tests for LandslideGuard NER FastAPI backend."""

import base64
import json
import unittest
from unittest.mock import AsyncMock, MagicMock, patch
from urllib.error import URLError

import httpx
from fastapi.testclient import TestClient

from app.main import REGIONS, app

ONE_PIXEL_PNG_B64 = base64.b64encode(
    b"\x89PNG\r\n\x1a\n\x00\x00\x00\rIHDR\x00\x00\x00\x01\x00\x00\x00\x01"
    b"\x08\x06\x00\x00\x00\x1f\x15c4\x00\x00\x00\nIDATx\x9cc\x00\x01\x00\x00"
    b"\x05\x00\x01\r\n-\xb4\x00\x00\x00\x00IEND\xaeB`\x82"
).decode("ascii")
VALID_DATA_URL = f"data:image/png;base64,{ONE_PIXEL_PNG_B64}"


def _sample_open_meteo_payload(rain_mm=2.5, prob=60):
    return {
        "timezone": "Asia/Kolkata",
        "current": {
            "time": "2026-10-14T10:00",
            "temperature_2m": 24.5,
            "relative_humidity_2m": 82,
            "precipitation": 0.4,
            "weather_code": 61,
        },
        "hourly": {
            "time": [f"2026-10-14T{h:02d}:00" for h in range(10, 24)]
            + [f"2026-10-15T{h:02d}:00" for h in range(0, 12)],
            "precipitation": [rain_mm] * 26,
            "precipitation_probability": [prob] * 26,
            "soil_moisture_0_to_7cm": [0.34] * 26,
        },
    }


def _valid_analyze_payload():
    return {
        "images": {
            "rgb": VALID_DATA_URL,
            "swir": VALID_DATA_URL,
            "nir": VALID_DATA_URL,
            "ndmi": VALID_DATA_URL,
            "ndvi": VALID_DATA_URL,
            "bsi": VALID_DATA_URL,
            "tct_wetness": VALID_DATA_URL,
        },
        "metadata": {
            "latitude": 26.1445,
            "longitude": 91.7362,
            "capture_month": 7,
            "cloud_cover": 12.5,
            "movement_type": "slide",
        },
    }


class LandslideApiTests(unittest.TestCase):
    def setUp(self):
        self.client = TestClient(app)

    def test_health_returns_ok(self):
        res = self.client.get("/api/health")
        self.assertEqual(res.status_code, 200)
        body = res.json()
        self.assertEqual(body["status"], "ok")
        self.assertEqual(body["service"], "LandslideGuard NER")

    def test_weather_regions_returns_eight_ner_cities(self):
        res = self.client.get("/api/weather/regions")
        self.assertEqual(res.status_code, 200)
        regions = res.json()["regions"]
        self.assertEqual(len(regions), 8)
        self.assertEqual(regions[0]["id"], "arunachal")

    def test_sample_landslides_returns_geojson_with_disclaimer(self):
        res = self.client.get("/api/sample-landslides")
        self.assertEqual(res.status_code, 200)
        body = res.json()
        self.assertEqual(body["type"], "FeatureCollection")
        self.assertEqual(len(body["features"]), 8)
        self.assertIn("Illustrative sample", body["disclaimer"])

    def test_regional_weather_single_city_with_fixture(self):
        mock_response = MagicMock()
        mock_response.json.return_value = _sample_open_meteo_payload(rain_mm=1.5, prob=75)
        mock_response.raise_for_status.return_value = None

        mock_client = AsyncMock()
        mock_client.__aenter__.return_value = mock_client
        mock_client.get.return_value = mock_response

        with patch("app.main.httpx.AsyncClient", return_value=mock_client):
            res = self.client.get("/api/weather/assam")

        self.assertEqual(res.status_code, 200)
        body = res.json()
        self.assertEqual(body["region"]["city"], "Guwahati")
        self.assertEqual(body["next_24h_rain_mm"], 36.0)
        self.assertEqual(body["max_rain_probability"], 75)
        self.assertEqual(len(body["outlook"]), 24)

    def test_all_regional_weather_with_fixture(self):
        mock_response = MagicMock()
        mock_response.json.return_value = [_sample_open_meteo_payload(rain_mm=1.0, prob=40) for _ in REGIONS]
        mock_response.raise_for_status.return_value = None

        mock_client = AsyncMock()
        mock_client.__aenter__.return_value = mock_client
        mock_client.get.return_value = mock_response

        with patch("app.main.httpx.AsyncClient", return_value=mock_client):
            res = self.client.get("/api/weather")

        self.assertEqual(res.status_code, 200)
        body = res.json()
        self.assertEqual(len(body["regions"]), 8)
        self.assertEqual(body["regions"][0]["next_24h_rain_mm"], 24.0)

    def test_unknown_region_returns_404(self):
        res = self.client.get("/api/weather/unknown-state")
        self.assertEqual(res.status_code, 404)

    def test_weather_provider_failure_returns_502(self):
        mock_client = AsyncMock()
        mock_client.__aenter__.return_value = mock_client
        mock_client.get.side_effect = httpx.ConnectError("upstream unreachable")

        with patch("app.main.httpx.AsyncClient", return_value=mock_client):
            res_all = self.client.get("/api/weather")
            res_one = self.client.get("/api/weather/assam")

        self.assertEqual(res_all.status_code, 502)
        self.assertEqual(res_one.status_code, 502)
        self.assertIn("temporarily unavailable", res_all.json()["detail"])

    def test_model_status_offline_gracefully(self):
        with patch("app.routers.model_analysis.urlopen", side_effect=URLError("connection refused")):
            res = self.client.get("/api/model/status")
        self.assertEqual(res.status_code, 200)
        body = res.json()
        self.assertFalse(body["ready"])

    def test_model_status_online(self):
        mock_resp = MagicMock()
        mock_resp.status = 200
        mock_resp.__enter__.return_value = mock_resp
        with patch("app.routers.model_analysis.urlopen", return_value=mock_resp):
            res = self.client.get("/api/model/status")
        self.assertEqual(res.status_code, 200)
        self.assertTrue(res.json()["ready"])

    def test_model_analyze_rejects_invalid_image_data_url(self):
        payload = _valid_analyze_payload()
        payload["images"]["rgb"] = "not-a-data-url"
        res = self.client.post("/api/model/analyze", json=payload)
        self.assertEqual(res.status_code, 422)

    def test_model_analyze_rejects_out_of_range_metadata(self):
        payload = _valid_analyze_payload()
        payload["metadata"]["capture_month"] = 13
        res = self.client.post("/api/model/analyze", json=payload)
        self.assertEqual(res.status_code, 422)

    def test_model_analyze_returns_503_when_llama_offline(self):
        payload = _valid_analyze_payload()
        with patch("app.routers.model_analysis.urlopen", side_effect=URLError("connection refused")):
            res = self.client.post("/api/model/analyze", json=payload)
        self.assertEqual(res.status_code, 503)
        self.assertIn("unavailable", res.json()["detail"])

    def test_model_analyze_returns_experimental_output_when_online(self):
        payload = _valid_analyze_payload()
        mock_resp = MagicMock()
        mock_resp.read.return_value = json.dumps(
            {"choices": [{"message": {"content": '{"hazard_risk":"low","image_quality_limited":false}'}}]}
        ).encode("utf-8")
        mock_resp.__enter__.return_value = mock_resp
        with patch("app.routers.model_analysis.urlopen", return_value=mock_resp):
            res = self.client.post("/api/model/analyze", json=payload)
        self.assertEqual(res.status_code, 200)
        body = res.json()
        self.assertTrue(body["experimental"])
        self.assertIn("hazard_risk", body["analysis"])


if __name__ == "__main__":
    unittest.main()
