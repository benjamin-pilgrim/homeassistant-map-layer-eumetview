"""Tests for the EUMETView map-layer provider."""

from __future__ import annotations

import asyncio
import unittest

from custom_components.map_layer_eumetview.provider import (
    EUMETVIEW_ATTRIBUTION,
    EUMETVIEW_DISPLAY_MAX_ZOOM,
    EUMETVIEW_PROVIDER_ID,
    EUMETVIEW_REFRESH_SECONDS,
    EUMETVIEW_WMS_URL,
    EumetviewProvider,
    eumetview_getmap_params,
    eumetview_layer,
    expand_wms_time_value,
    parse_eumetview_time_dimensions,
    xyz_tile_bbox,
)


class FakeResponse:
    """Async context manager response for provider tests."""

    def __init__(
        self,
        *,
        status: int = 200,
        body: bytes = b"tile",
        content_type: str = "image/png",
    ) -> None:
        self.status = status
        self._body = body
        self.headers = {"Content-Type": content_type}

    async def __aenter__(self) -> "FakeResponse":
        return self

    async def __aexit__(self, exc_type: object, exc: object, tb: object) -> None:
        return None

    async def read(self) -> bytes:
        return self._body


class FakeSession:
    """Fake client session that records requested URLs and params."""

    def __init__(self, responses: list[FakeResponse] | FakeResponse) -> None:
        if isinstance(responses, list):
            self.responses = responses
        else:
            self.responses = [responses]
        self.urls: list[str] = []
        self.params: list[dict[str, str]] = []
        self.headers: list[dict[str, str]] = []

    def get(self, url: str, **kwargs: object) -> FakeResponse:
        self.urls.append(url)
        self.params.append(dict(kwargs.get("params", {})))
        self.headers.append(dict(kwargs.get("headers", {})))
        return self.responses.pop(0)


class EumetviewProviderTest(unittest.TestCase):
    """EUMETView provider behavior."""

    def test_metadata_exposes_public_wms_layers_with_time_dimensions(self) -> None:
        session = FakeSession(FakeResponse(body=CAPABILITIES_XML))
        provider = EumetviewProvider(session)

        layers = asyncio.run(provider.async_list_layers())

        self.assertEqual(
            [layer.layer_id for layer in layers],
            [
                "msg_fes_rgb_natural",
                "msg_fes_rgb_airmass",
                "msg_fes_ir108",
                "mtg_fd_rgb_truecolour",
                "mtg_fd_rgb_geocolour",
            ],
        )
        first = layers[0]
        self.assertEqual(first.provider_id, EUMETVIEW_PROVIDER_ID)
        self.assertEqual(first.kind, "xyz_tile")
        self.assertEqual(first.projection, "EPSG:3857")
        self.assertEqual(first.tile_scheme, "xyz")
        self.assertEqual(first.tile_size, 256)
        self.assertEqual(first.min_zoom, 0)
        self.assertEqual(first.max_zoom, EUMETVIEW_DISPLAY_MAX_ZOOM)
        self.assertEqual(first.max_native_zoom, 8)
        self.assertEqual(first.attribution, EUMETVIEW_ATTRIBUTION)
        self.assertEqual(first.content_type, "image/png")
        self.assertIsNotNone(first.dimensions)
        assert first.dimensions is not None
        assert first.dimensions.time is not None
        self.assertEqual(
            first.dimensions.time.values,
            [
                "2026-07-04T16:00:00Z",
                "2026-07-04T16:15:00Z",
                "2026-07-04T16:30:00Z",
                "2026-07-04T16:45:00Z",
                "2026-07-04T17:00:00Z",
                "2026-07-04T17:15:00Z",
                "2026-07-04T17:30:00Z",
                "2026-07-04T17:45:00Z",
                "2026-07-04T18:00:00Z",
                "2026-07-04T18:15:00Z",
                "2026-07-04T18:30:00Z",
                "2026-07-04T18:45:00Z",
            ],
        )
        self.assertEqual(first.dimensions.time.default, "2026-07-04T18:45:00Z")
        self.assertEqual(
            first.dimensions.time.refresh_interval_seconds,
            EUMETVIEW_REFRESH_SECONDS,
        )
        self.assertIn("User-Agent", session.headers[0])

    def test_fetches_tile_with_server_side_wms_getmap_params(self) -> None:
        session = FakeSession(FakeResponse(body=b"\x89PNG\r\n\x1a\n"))
        provider = EumetviewProvider(session)

        tile = asyncio.run(
            provider.async_get_tile(
                "msg_fes_rgb_natural",
                z=3,
                x=4,
                y=2,
                dimensions={"time": "2026-07-04T18:45:00Z"},
                options={},
            )
        )

        layer = eumetview_layer("msg_fes_rgb_natural")
        assert layer is not None
        self.assertEqual(session.urls, [EUMETVIEW_WMS_URL])
        self.assertEqual(
            session.params,
            [
                eumetview_getmap_params(
                    layer,
                    z=3,
                    x=4,
                    y=2,
                    time="2026-07-04T18:45:00Z",
                )
            ],
        )
        self.assertEqual(tile.status, 200)
        self.assertEqual(tile.content, b"\x89PNG\r\n\x1a\n")
        self.assertEqual(tile.content_type, "image/png")
        self.assertEqual(tile.cache_seconds, EUMETVIEW_REFRESH_SECONDS)

    def test_upstream_404_returns_empty_tile_response(self) -> None:
        provider = EumetviewProvider(FakeSession(FakeResponse(status=404)))

        tile = asyncio.run(
            provider.async_get_tile(
                "msg_fes_rgb_natural",
                z=3,
                x=4,
                y=2,
                dimensions={"time": "2026-07-04T18:45:00Z"},
                options={},
            )
        )

        self.assertEqual(tile.status, 204)

    def test_upstream_error_returns_bad_gateway(self) -> None:
        provider = EumetviewProvider(FakeSession(FakeResponse(status=500)))

        tile = asyncio.run(
            provider.async_get_tile(
                "msg_fes_rgb_natural",
                z=3,
                x=4,
                y=2,
                dimensions={"time": "2026-07-04T18:45:00Z"},
                options={},
            )
        )

        self.assertEqual(tile.status, 502)

    def test_non_image_success_returns_bad_gateway(self) -> None:
        provider = EumetviewProvider(
            FakeSession(FakeResponse(status=200, content_type="text/xml"))
        )

        tile = asyncio.run(
            provider.async_get_tile(
                "msg_fes_rgb_natural",
                z=3,
                x=4,
                y=2,
                dimensions={"time": "2026-07-04T18:45:00Z"},
                options={},
            )
        )

        self.assertEqual(tile.status, 502)


class EumetviewMathTest(unittest.TestCase):
    """EUMETView bbox and parameter behavior."""

    def test_xyz_bbox_for_web_mercator_world_tile(self) -> None:
        self.assertEqual(
            xyz_tile_bbox(z=0, x=0, y=0),
            (
                -20037508.342789244,
                -20037508.342789244,
                20037508.342789244,
                20037508.342789244,
            ),
        )

    def test_xyz_bbox_for_child_tile(self) -> None:
        minx, miny, maxx, maxy = xyz_tile_bbox(z=1, x=1, y=1)

        self.assertAlmostEqual(minx, 0.0)
        self.assertAlmostEqual(miny, -20037508.342789244)
        self.assertAlmostEqual(maxx, 20037508.342789244)
        self.assertAlmostEqual(maxy, 0.0)

    def test_getmap_params_use_epsg3857_bbox_and_core_time_dimension(self) -> None:
        layer = eumetview_layer("mtg_fd_rgb_truecolour")
        assert layer is not None

        params = eumetview_getmap_params(
            layer, z=1, x=1, y=1, time="2026-07-04T18:40:00Z"
        )

        self.assertEqual(params["layers"], "mtg_fd:rgb_truecolour")
        self.assertEqual(params["crs"], "EPSG:3857")
        self.assertEqual(
            params["bbox"],
            "0.000000,-20037508.342789,20037508.342789,0.000000",
        )
        self.assertEqual(params["width"], "256")
        self.assertEqual(params["height"], "256")
        self.assertEqual(params["format"], "image/png")
        self.assertEqual(params["transparent"], "true")
        self.assertEqual(params["time"], "2026-07-04T18:40:00Z")

    def test_parse_capabilities_time_dimensions_for_allowlist_only(self) -> None:
        dimensions = parse_eumetview_time_dimensions(CAPABILITIES_XML)

        self.assertIn("msg_fes:rgb_natural", dimensions)
        self.assertNotIn("not_allowed:layer", dimensions)

    def test_expands_recent_interval_values_without_iterating_full_archive(self) -> None:
        values = expand_wms_time_value(
            "2020-09-01T00:00:00.000Z/2026-07-04T18:45:00.000Z/PT15M"
        )

        self.assertEqual(len(values), 12)
        self.assertEqual(values[0], "2026-07-04T16:00:00Z")
        self.assertEqual(values[-1], "2026-07-04T18:45:00Z")


CAPABILITIES_XML = b"""<?xml version="1.0" encoding="UTF-8"?>
<WMS_Capabilities version="1.3.0" xmlns="http://www.opengis.net/wms">
  <Capability>
    <Layer>
      <Layer>
        <Name>msg_fes:rgb_natural</Name>
        <Title>Natural Colour RGB - MSG - 0 degree</Title>
        <CRS>EPSG:3857</CRS>
        <Dimension name="time" default="2026-07-04T18:45:00Z">2020-09-01T00:00:00.000Z/2026-07-04T18:45:00.000Z/PT15M</Dimension>
      </Layer>
      <Layer>
        <Name>msg_fes:rgb_airmass</Name>
        <Title>Airmass RGB - MSG - 0 degree</Title>
        <CRS>EPSG:3857</CRS>
        <Dimension name="time" default="2026-07-04T18:45:00Z">2020-09-01T00:00:00.000Z/2026-07-04T18:45:00.000Z/PT15M</Dimension>
      </Layer>
      <Layer>
        <Name>msg_fes:ir108</Name>
        <Title>High Rate SEVIRI IR10.8 Image - MSG - 0 degree</Title>
        <CRS>EPSG:3857</CRS>
        <Dimension name="time" default="2026-07-04T18:45:00Z">2020-09-01T00:00:00.000Z/2026-07-04T18:45:00.000Z/PT15M</Dimension>
      </Layer>
      <Layer>
        <Name>mtg_fd:rgb_truecolour</Name>
        <Title>True Colour RGB - MTG-I - 0 degree</Title>
        <CRS>EPSG:3857</CRS>
        <Dimension name="time" default="2026-07-04T18:40:00Z">2024-09-23T02:00:00.000Z/2026-07-04T18:40:00.000Z/PT10M</Dimension>
      </Layer>
      <Layer>
        <Name>mtg_fd:rgb_geocolour</Name>
        <Title>Geo Colour RGB - MTG-I - 0 degree</Title>
        <CRS>EPSG:3857</CRS>
        <Dimension name="time" default="2026-07-04T18:40:00Z">2024-09-23T00:00:00.000Z/2026-07-04T18:40:00.000Z/PT10M</Dimension>
      </Layer>
      <Layer>
        <Name>not_allowed:layer</Name>
        <Title>Not Allowed</Title>
        <CRS>EPSG:3857</CRS>
        <Dimension name="time" default="2026-07-04T18:45:00Z">2026-07-04T18:45:00Z</Dimension>
      </Layer>
    </Layer>
  </Capability>
</WMS_Capabilities>
"""


if __name__ == "__main__":
    unittest.main()
