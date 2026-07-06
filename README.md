# Map Layer EUMETView

Home Assistant custom integration that adapts selected public EUMETView WMS
layers into XYZ raster tiles for the generic `map_layer` integration.

The provider keeps upstream WMS request details server-side and exposes only
short-lived `map_layer` tile tokens to the frontend.

## Installation

1. Install the `Map Layer` integration first.
2. In HACS, add this repository as a custom repository with category
   `Integration`.
3. Install `Map Layer EUMETView`.
4. Restart Home Assistant.
5. Add `Map Layer EUMETView` from Settings > Devices & services.

## Development

Run tests with the core map-layer repo on `PYTHONPATH`:

```sh
PYTHONPATH=/path/to/homeassistant-map-layer:/path/to/homeassistant-map-layer-eumetview \
  python -m unittest discover -s tests
```
