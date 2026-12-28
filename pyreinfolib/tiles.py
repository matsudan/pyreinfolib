"""Tile coordinate helpers for the endpoints addressed by XYZ tiles.

Most of the published API is addressed by tile coordinates rather than by place, so a caller
holding a latitude and longitude cannot reach those endpoints without this conversion. Every
user of them would otherwise write the same arithmetic.

The grid is 地理院タイル's. Every tile endpoint's manual page links 国土地理院's tile coordinate page
for it, and 国土地理院 defines the scheme as Mercator with everything beyond ±85.0511 degrees
dropped, so that what is left projects to a square: zoom 0 is that square as a single tile, each
further level splits every tile into four, and (0, 0) is the north-west corner, with `x` counted
east and `y` counted south. Counting `y` from the north is what separates the scheme from TMS.

See https://maps.gsi.go.jp/development/siyou.html

Nothing here needs a `Client`, an API key or a network, so these are plain functions.

Note that the naming rule in CONTRIBUTING.md does not apply in this module. There is no API
name to derive from: tiles are a web mapping concept, not a Real Estate Information Library
one. The vocabulary is the established one for the domain instead -- a tile *contains* a
point, a set of tiles *covers* an extent.
"""

import math
from collections.abc import Iterator
from typing import NamedTuple

# The latitude at which the projected world is square, which is where 国土地理院 cuts the grid
# off. It gives the figure as 約85.0511 度; this is atan(sinh(π)) in degrees, the value in full.
# Beyond it the projection runs to infinity, so the poles are outside the grid entirely.
MAX_LATITUDE = 85.0511287798


class Tile(NamedTuple):
    """An XYZ tile address.

    The fields are ordered to match the client's tile methods, so a tile can be unpacked
    straight into one:

        client.get_number_of_passengers_per_station(*tile)
    """

    z: int
    x: int
    y: int


class Bounds(NamedTuple):
    """The geographic extent of a tile, in degrees.

    Ordered west, south, east, north, which is the order `covering` takes and the order
    GeoJSON uses for a bounding box.
    """

    west: float
    south: float
    east: float
    north: float


def _check_zoom(z: int) -> None:
    if z < 0:
        raise ValueError(f"`z` must not be negative, got {z}.")


def _check_lon(lon: float) -> None:
    if not -180.0 <= lon <= 180.0:
        raise ValueError(f"`lon` must be between -180 and 180, got {lon}.")


def _check_lat(lat: float) -> None:
    # Rejecting rather than clamping: a value out of range is a mistake to report, not a point
    # to move to the nearest one that can be placed.
    if not -MAX_LATITUDE <= lat <= MAX_LATITUDE:
        raise ValueError(
            f"`lat` must be between {-MAX_LATITUDE} and {MAX_LATITUDE}, got {lat}. "
            "Web Mercator cannot represent latitudes beyond that. Check whether a longitude "
            "reached a latitude argument: Japan spans 122E to 154E, and every one of those is "
            "out of range for a latitude."
        )


def containing(*, lon: float, lat: float, z: int) -> Tile:
    """Return the tile that contains a point.

    Keyword only on purpose. GeoJSON and most tile libraries order a point longitude first,
    while the API's own audience thinks of it as 緯度経度, latitude first. Naming the
    arguments removes the question rather than settling it.

    :param lon: Longitude in degrees.
    :param lat: Latitude in degrees.
    :param z: Zoom level. Each endpoint documents the levels it accepts.
    :return: The tile containing the point.
    :raises ValueError: If `z` is negative, or the point is outside the projected world.
    """
    _check_zoom(z)
    _check_lon(lon)
    _check_lat(lat)

    n = 2**z
    x = int((lon + 180.0) / 360.0 * n)
    y = int((1.0 - math.asinh(math.tan(math.radians(lat))) / math.pi) / 2.0 * n)

    # A point exactly on the world's eastern or southern edge computes to `n`, one past the
    # last tile in that row or column.
    return Tile(z, min(x, n - 1), min(y, n - 1))


def bounds(tile: Tile) -> Bounds:
    """Return the geographic extent of a tile.

    Takes a `Tile` rather than three numbers so that `x` and `y` cannot be swapped, which is
    a mistake that produces a valid tile somewhere else entirely.

    :param tile: The tile to measure.
    :return: Its extent in degrees.
    """
    z, x, y = tile
    _check_zoom(z)
    n = 2**z

    return Bounds(
        west=_lon_at(x, n),
        south=_lat_at(y + 1, n),
        east=_lon_at(x + 1, n),
        north=_lat_at(y, n),
    )


def _lon_at(column: int, n: int) -> float:
    """The longitude of the western edge of `column`, in a grid `n` tiles wide."""
    return column / n * 360.0 - 180.0


def _lat_at(row: int, n: int) -> float:
    """The latitude of the northern edge of `row`, in a grid `n` tiles high."""
    return math.degrees(math.atan(math.sinh(math.pi * (1.0 - 2.0 * row / n))))


def _corner_tiles(west: float, south: float, east: float, north: float, z: int) -> tuple[int, int, int, int]:
    """Return the columns and rows of the covering tiles: `x` from, `y` from, `x` to, `y` to.

    Inclusive at both ends, and as numbers rather than as `Tile`s, so that nothing is built
    before `covering` yields it.
    """
    if west > east:
        raise ValueError(f"`west` must not be east of `east`, got west={west}, east={east}.")
    if south > north:
        raise ValueError(f"`south` must not be north of `north`, got south={south}, north={north}.")

    top_left = containing(lon=west, lat=north, z=z)
    bottom_right = containing(lon=east, lat=south, z=z)
    n = 2**z
    x0, y0, x1, y1 = top_left.x, top_left.y, bottom_right.x, bottom_right.y

    # A tile that meets the box only along an edge does not overlap it, so it is stepped past.
    # There are two ways to land on one. `containing` puts a point on an edge into the tile
    # east or south of it, which is right for `west` and `north` but one too far for `east`
    # and `south`. And a latitude taken from `bounds` does not always convert back to the row
    # it came from: floating point can put it one row to either side. Comparing against the
    # edges `bounds` itself reports settles both, with no tolerance to choose.
    #
    # `west` gets no such step because a longitude from `bounds` converts back to its own
    # column. `test_a_tiles_own_bounds_yield_that_tile_only` would fail if that stopped holding.
    #
    # Never past the opposite corner, so a box with no width or no height still yields a tile.
    if x0 < x1 and _lon_at(x1, n) >= east:
        x1 -= 1
    if y0 < y1 and _lat_at(y0 + 1, n) >= north:
        y0 += 1
    if y0 < y1 and _lat_at(y1, n) <= south:
        y1 -= 1

    return x0, y0, x1, y1


def _tiles_between(z: int, x0: int, y0: int, x1: int, y1: int) -> Iterator[Tile]:
    for y in range(y0, y1 + 1):
        for x in range(x0, x1 + 1):
            yield Tile(z, x, y)


def covering(*, west: float, south: float, east: float, north: float, z: int) -> Iterator[Tile]:
    """Yield every tile that overlaps a bounding box, row by row from the north-west corner.

    An iterator rather than a list, because each tile is one request against an API that asks
    to be called with gaps between calls, and the counts get large quickly: a Tokyo ward is
    covered by 30 tiles at zoom 15, and Tokyo prefecture by several thousand. Yielding lets
    the caller pace itself or stop early. Use `count_covering` to find out how many there are
    before committing to the loop.

    A box that crosses the antimeridian is rejected rather than wrapped. The API's data does
    not reach it, so wrapping would be untested behaviour serving no caller.

    :param west: Western edge, longitude in degrees.
    :param south: Southern edge, latitude in degrees.
    :param east: Eastern edge, longitude in degrees.
    :param north: Northern edge, latitude in degrees.
    :param z: Zoom level.
    :return: The covering tiles.
    :raises ValueError: If the box is inverted, or an edge is outside the projected world.
      Raised by this call, before any tile is yielded, so a `try` around the loop is not where
      it lands.
    """
    # Yielding is delegated so that this stays an ordinary function and the box is checked by
    # the call the caller wrote. A generator body does not run until the first tile is asked
    # for, which would put the `ValueError` wherever the iteration happens to be -- inside a
    # worker, or in a loop whose `try` is there for the request rather than for the box.
    x0, y0, x1, y1 = _corner_tiles(west, south, east, north, z)

    return _tiles_between(z, x0, y0, x1, y1)


def count_covering(*, west: float, south: float, east: float, north: float, z: int) -> int:
    """Return how many tiles `covering` would yield, without yielding them.

    Worth checking first: at zoom 15 a prefecture-sized box runs to thousands of tiles, and
    therefore thousands of requests.

    :param west: Western edge, longitude in degrees.
    :param south: Southern edge, latitude in degrees.
    :param east: Eastern edge, longitude in degrees.
    :param north: Northern edge, latitude in degrees.
    :param z: Zoom level.
    :return: The number of covering tiles.
    :raises ValueError: If the box is inverted, or an edge is outside the projected world.
    """
    x0, y0, x1, y1 = _corner_tiles(west, south, east, north, z)

    return (x1 - x0 + 1) * (y1 - y0 + 1)
