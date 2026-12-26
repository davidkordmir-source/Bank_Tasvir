# Global display layer for Bank Tasvir 0.13.0

Credit to NASA Earth Observatory, Blue Marble Next Generation, Reto Stöckli
(NASA GSFC) and the MODIS team. The August 2004 composite includes shaded
topography and bathymetry. The application is independent of NASA.

* [Source images, August, 500 m](https://science.nasa.gov/earth/earth-observatory/blue-marble-next-generation/base-topography-bathymetry/)
* [Earth Observatory reuse and credit guidance](https://science.nasa.gov/blogs/earth-matters/2012/04/10/share-and-share-alike/)
* [NASA media guidelines](https://www.nasa.gov/nasa-brand-center/images-and-media/)

The eight original 21600 × 21600 JPEG quadrants A1 through D2 are assembled in
geographic longitude/latitude order at the source grid resolution. A1 starts
at 180°W, 90°N. Each quadrant spans 90° × 90°. The redistributed file is a
tiled EPSG:4326 GeoTIFF with YCbCr JPEG quality 85 and eight averaged internal
overview levels. This is a historical, processed visual reference. At the
equator its grid spacing is about 464 m. Use the original georeferenced
imagery in your catalog for pixel values, dates and analysis.

The application does no downloading. For maintainers, tools/build_satellite.py
contains all eight source checksums and the NASA URL pattern. Supply cached
JPEGs named 21600x21600.A1.jpg through 21600x21600.D2.jpg. The optional
--download flag is solely for the development machine. Different GDAL and
JPEG versions may produce different file hashes.

For the downloadable Windows build, the same file is stored as six contiguous
parts satellite.tif.001 through satellite.tif.006. The program reads the parts
in place. The SHA-256 below applies to their concatenation in numeric order.

    0302852832e469fdcdebe7c4100214ef4865242219f95d4e737f1a513e3e290f

The smaller fallback bmng.jpg retains the separate credits in LICENSE.basemap.txt.
