"""EUMETView WMS-to-XYZ map-layer provider."""

from __future__ import annotations

from collections.abc import Mapping
from dataclasses import dataclass
from datetime import UTC, datetime, timedelta
from math import pi
import xml.etree.ElementTree as ET
from typing import Any, Protocol

from custom_components.map_layer import (
    LayerDimensions,
    MapLayerMetadata,
    TileResponse,
    TimeDimension,
)


class ClientSession(Protocol):
    """Small subset of the aiohttp client session used by this provider."""

    def get(self, url: str, **kwargs: Any) -> Any:
        """Return an async context manager for an HTTP GET request."""


EUMETVIEW_PROVIDER_ID = "eumetview"
EUMETVIEW_ATTRIBUTION = "EUMETSAT EUMETView"
EUMETVIEW_WMS_URL = "https://view.eumetsat.int/geoserver/ows"
EUMETVIEW_CAPABILITIES_URL = "https://view.eumetsat.int/geoserver/wms"
EUMETVIEW_USER_AGENT = "homeassistant-map-layer-eumetview/0.0.1"
EUMETVIEW_TILE_SIZE = 256
EUMETVIEW_DISPLAY_MAX_ZOOM = 12
EUMETVIEW_REFRESH_SECONDS = 10 * 60
EUMETVIEW_TIME_FRAME_COUNT = 12
WEB_MERCATOR_HALF_WORLD = 20037508.342789244

_WMS_NS = {"w": "http://www.opengis.net/wms"}


@dataclass(frozen=True, slots=True)
class EumetviewLayer:
    """Static public EUMETView layer definition."""

    layer_id: str
    title: str
    wms_layer: str
    max_native_zoom: int = 8
    transparent: bool = True
    content_type: str = "image/png"


EUMETVIEW_LAYERS: tuple[EumetviewLayer, ...] = (
    EumetviewLayer(
        layer_id="msg_fes_rgb_natural",
        title="Natural Colour RGB (MSG 0 Degree)",
        wms_layer="msg_fes:rgb_natural",
    ),
    EumetviewLayer(
        layer_id="msg_fes_rgb_airmass",
        title="Airmass RGB (MSG 0 Degree)",
        wms_layer="msg_fes:rgb_airmass",
    ),
    EumetviewLayer(
        layer_id="msg_fes_ir108",
        title="IR10.8 Image (MSG 0 Degree)",
        wms_layer="msg_fes:ir108",
    ),
    EumetviewLayer(
        layer_id="mtg_fd_rgb_truecolour",
        title="True Colour RGB (MTG-I 0 Degree)",
        wms_layer="mtg_fd:rgb_truecolour",
        max_native_zoom=9,
    ),
    EumetviewLayer(
        layer_id="mtg_fd_rgb_geocolour",
        title="Geo Colour RGB (MTG-I 0 Degree)",
        wms_layer="mtg_fd:rgb_geocolour",
        max_native_zoom=9,
    ),
)


class EumetviewProvider:
    """Provider that adapts selected EUMETView WMS layers to XYZ tiles."""

    provider_id = EUMETVIEW_PROVIDER_ID

    def __init__(self, session: ClientSession) -> None:
        """Initialize the provider with a Home Assistant HTTP client session."""

        self._session = session
        self._capabilities_cache: tuple[datetime, dict[str, TimeDimension]] | None = None

    async def async_list_layers(self) -> list[MapLayerMetadata]:
        """Return public EUMETView layer metadata."""

        time_dimensions = await self._async_time_dimensions()
        layers: list[MapLayerMetadata] = []
        for layer in EUMETVIEW_LAYERS:
            dimensions = None
            if layer.wms_layer in time_dimensions:
                dimensions = LayerDimensions(time=time_dimensions[layer.wms_layer])
            layers.append(
                MapLayerMetadata(
                    provider_id=self.provider_id,
                    layer_id=layer.layer_id,
                    title=layer.title,
                    kind="xyz_tile",
                    projection="EPSG:3857",
                    tile_scheme="xyz",
                    tile_size=EUMETVIEW_TILE_SIZE,
                    min_zoom=0,
                    max_zoom=EUMETVIEW_DISPLAY_MAX_ZOOM,
                    max_native_zoom=layer.max_native_zoom,
                    attribution=EUMETVIEW_ATTRIBUTION,
                    content_type=layer.content_type,
                    dimensions=dimensions,
                )
            )
        return layers

    async def async_get_tile(
        self,
        layer_id: str,
        *,
        z: int,
        x: int,
        y: int,
        dimensions: Mapping[str, Any],
        options: Mapping[str, Any],
    ) -> TileResponse:
        """Fetch one EUMETView WMS map tile for XYZ coordinates."""

        layer = eumetview_layer(layer_id)
        if layer is None:
            return TileResponse(status=404)

        params = eumetview_getmap_params(
            layer,
            z=z,
            x=x,
            y=y,
            time=str(dimensions["time"]) if "time" in dimensions else None,
        )
        try:
            async with self._session.get(
                EUMETVIEW_WMS_URL,
                params=params,
                headers={"User-Agent": EUMETVIEW_USER_AGENT},
            ) as response:
                if response.status == 404:
                    return TileResponse(status=204)
                if response.status != 200:
                    return TileResponse(status=502)

                content_type = response.headers.get(
                    "Content-Type", layer.content_type
                ).split(";", 1)[0]
                if not content_type.startswith("image/"):
                    return TileResponse(status=502)

                return TileResponse(
                    content=await response.read(),
                    content_type=content_type or layer.content_type,
                    cache_seconds=EUMETVIEW_REFRESH_SECONDS,
                )
        except Exception:
            return TileResponse(status=502)

    async def _async_time_dimensions(self) -> dict[str, TimeDimension]:
        """Return cached time dimensions parsed from EUMETView capabilities."""

        now = datetime.now(UTC)
        if self._capabilities_cache is not None:
            fetched_at, dimensions = self._capabilities_cache
            if (now - fetched_at).total_seconds() < EUMETVIEW_REFRESH_SECONDS:
                return dimensions

        try:
            async with self._session.get(
                EUMETVIEW_CAPABILITIES_URL,
                params={
                    "request": "GetCapabilities",
                    "service": "WMS",
                    "version": "1.3.0",
                },
                headers={"User-Agent": EUMETVIEW_USER_AGENT},
            ) as response:
                if response.status != 200:
                    raise ValueError("capabilities request failed")
                dimensions = parse_eumetview_time_dimensions(
                    (await response.read()).decode()
                )
        except Exception:
            dimensions = {}

        self._capabilities_cache = (now, dimensions)
        return dimensions


def eumetview_layer(layer_id: str) -> EumetviewLayer | None:
    """Return a known EUMETView layer definition by public layer id."""

    for layer in EUMETVIEW_LAYERS:
        if layer.layer_id == layer_id:
            return layer
    return None


def eumetview_getmap_params(
    layer: EumetviewLayer, *, z: int, x: int, y: int, time: str | None = None
) -> dict[str, str]:
    """Return EUMETView WMS GetMap params for one XYZ tile."""

    minx, miny, maxx, maxy = xyz_tile_bbox(z=z, x=x, y=y)
    params = {
        "service": "WMS",
        "version": "1.3.0",
        "request": "GetMap",
        "layers": layer.wms_layer,
        "styles": "",
        "crs": "EPSG:3857",
        "bbox": f"{minx:.6f},{miny:.6f},{maxx:.6f},{maxy:.6f}",
        "width": str(EUMETVIEW_TILE_SIZE),
        "height": str(EUMETVIEW_TILE_SIZE),
        "format": layer.content_type,
        "transparent": "true" if layer.transparent else "false",
    }
    if time:
        params["time"] = time
    return params


def xyz_tile_bbox(*, z: int, x: int, y: int) -> tuple[float, float, float, float]:
    """Return the EPSG:3857 bbox for an XYZ tile."""

    tiles = 2**z
    tile_span = 2 * WEB_MERCATOR_HALF_WORLD / tiles
    minx = -WEB_MERCATOR_HALF_WORLD + x * tile_span
    maxx = minx + tile_span
    maxy = WEB_MERCATOR_HALF_WORLD - y * tile_span
    miny = maxy - tile_span
    return minx, miny, maxx, maxy


def parse_eumetview_time_dimensions(xml_text: str) -> dict[str, TimeDimension]:
    """Parse time dimensions for the configured allowlisted WMS layers."""

    wanted = {layer.wms_layer for layer in EUMETVIEW_LAYERS}
    root = ET.fromstring(xml_text)
    dimensions: dict[str, TimeDimension] = {}
    for layer in root.findall(".//w:Layer", _WMS_NS):
        name = layer.findtext("w:Name", namespaces=_WMS_NS)
        if name not in wanted:
            continue

        dimension = None
        for candidate in layer.findall("w:Dimension", _WMS_NS):
            if candidate.attrib.get("name") == "time":
                dimension = candidate
                break
        if dimension is None:
            continue

        values = recent_wms_time_values((dimension.text or "").strip())
        default = normalize_wms_time(dimension.attrib.get("default", ""))
        if default and default not in values:
            values.append(default)
        values = sorted(dict.fromkeys(values))
        if default and values:
            dimensions[name] = TimeDimension(
                values=values,
                default=default,
                refresh_interval_seconds=EUMETVIEW_REFRESH_SECONDS,
            )
    return dimensions


def recent_wms_time_values(value: str) -> list[str]:
    """Return a small recent set of discrete WMS time values."""

    values: list[str] = []
    for part in value.split(","):
        values.extend(expand_wms_time_value(part.strip()))
    return sorted(dict.fromkeys(values))[-EUMETVIEW_TIME_FRAME_COUNT:]


def expand_wms_time_value(value: str) -> list[str]:
    """Expand a WMS time value or interval."""

    pieces = value.split("/")
    if len(pieces) != 3:
        normalized = normalize_wms_time(value)
        return [normalized] if normalized else []

    start = parse_wms_datetime(pieces[0])
    end = parse_wms_datetime(pieces[1])
    step = parse_wms_period(pieces[2])
    if step <= timedelta(0):
        return []

    frame_count = int((end - start) / step) + 1
    first_index = max(0, frame_count - EUMETVIEW_TIME_FRAME_COUNT)
    current = start + first_index * step
    values: list[str] = []
    while current <= end:
        values.append(format_wms_datetime(current))
        current += step
    return values


def normalize_wms_time(value: str) -> str:
    """Normalize EUMETView WMS timestamps to whole-second UTC strings."""

    if not value:
        return ""
    return format_wms_datetime(parse_wms_datetime(value))


def parse_wms_datetime(value: str) -> datetime:
    """Parse a WMS UTC timestamp."""

    return datetime.fromisoformat(value.replace("Z", "+00:00"))


def format_wms_datetime(value: datetime) -> str:
    """Format a datetime as a WMS UTC timestamp."""

    utc_value = value.astimezone(UTC).replace(microsecond=0)
    return utc_value.isoformat().replace("+00:00", "Z")


def parse_wms_period(value: str) -> timedelta:
    """Parse the ISO-8601 duration subset used by EUMETView capabilities."""

    if value == "P1D":
        return timedelta(days=1)
    if not value.startswith("PT"):
        raise ValueError(f"unsupported WMS period: {value}")
    rest = value[2:]
    minutes = 0
    seconds = 0
    if "M" in rest:
        minutes_text, rest = rest.split("M", 1)
        minutes = int(minutes_text or 0)
    if "S" in rest:
        seconds_text = rest.removesuffix("S")
        seconds = int(seconds_text or 0)
    return timedelta(minutes=minutes, seconds=seconds)
