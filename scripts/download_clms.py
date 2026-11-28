
import os
import math
import logging
import yaml

import geopandas as gpd
import rasterio

from dotenv import dotenv_values
from rasterio.mask import mask
from rasterio.transform import from_bounds

from sentinelhub import (
    SHConfig,
    DataCollection,
    SentinelHubRequest,
    BBox,
    CRS,
    MimeType
)


# ============================================================
# 1. YAML KONFIGURATION
# ============================================================

CONFIG_FILE = "config/config.yaml"

with open(CONFIG_FILE, "r", encoding="utf-8") as file:
    cfg = yaml.safe_load(file)


# ============================================================
# 2. LOGGING
# ============================================================

log_cfg = cfg.get("logging", {})

logging.basicConfig(
    level=getattr(
        logging,
        log_cfg.get("level", "INFO").upper(),
        logging.INFO
    ),
    format=log_cfg.get(
        "format",
        "%(asctime)s | %(levelname)s | %(message)s"
    ),
    datefmt=log_cfg.get(
        "date_format",
        "%H:%M:%S"
    )
)

logger = logging.getLogger("CLMS")


# ============================================================
# 3. CLMS KONFIGURATION
# ============================================================

clms_cfg = cfg["clms_download"]

if not clms_cfg.get("enabled", True):
    logger.info("CLMS-Download deaktiviert.")
    raise SystemExit(0)


YEAR = int(clms_cfg["year"])

RESOLUTION = float(
    clms_cfg["resolution"]
)

MAX_PIXELS = int(
    clms_cfg["max_pixels_per_dimension"]
)

TARGET_CRS = clms_cfg["target_crs"]

OUTPUT_DIR = clms_cfg["output_directory"]

FILENAME_SUFFIX = clms_cfg["filename_suffix"]

CLEANUP = clms_cfg.get("cleanup", True)

GEOJSON = cfg["input"]["polygon"]


# ============================================================
# 4. API-ZUGANGSDATEN
# ============================================================

credentials_cfg = clms_cfg["credentials"]

credentials = dotenv_values(
    credentials_cfg["env_file"]
)

CLIENT_ID = credentials.get(
    credentials_cfg["client_id_key"]
)

CLIENT_SECRET = credentials.get(
    credentials_cfg["client_secret_key"]
)

if not CLIENT_ID or not CLIENT_SECRET:
    raise ValueError(
        "Sentinel Hub Zugangsdaten fehlen!"
    )


# ============================================================
# 5. PRODUKTE
# ============================================================

PRODUCTS = {
    name: product
    for name, product in clms_cfg["products"].items()
    if product.get("enabled", True)
}

if not PRODUCTS:
    logger.warning(
        "Keine CLMS-Produkte aktiviert."
    )
    raise SystemExit(0)


# ============================================================
# 6. SENTINEL HUB KONFIGURATION
# ============================================================

sh_cfg = clms_cfg["sentinelhub"]

config = SHConfig()

config.sh_client_id = CLIENT_ID
config.sh_client_secret = CLIENT_SECRET

config.sh_token_url = sh_cfg["token_url"]
config.sh_base_url = sh_cfg["base_url"]


# ============================================================
# 7. GEOJSON EINLESEN
# ============================================================

logger.info("Lese Eingabegeometrie: %s", GEOJSON)

gdf = gpd.read_file(GEOJSON)

if gdf.empty:
    raise ValueError("GeoJSON ist leer!")

if gdf.crs is None:
    raise ValueError(
        "Die Eingabedatei besitzt kein definiertes CRS."
    )

# Geometrien reparieren
gdf["geometry"] = gdf.geometry.make_valid()

# Leere Geometrien entfernen
gdf = gdf[
    gdf.geometry.notna()
    & ~gdf.geometry.is_empty
]

if gdf.empty:
    raise ValueError(
        "Keine gültigen Geometrien vorhanden!"
    )

# Geometrien vereinigen
aoi = gdf.geometry.union_all()

# In Ziel-CRS transformieren
aoi_gdf = gpd.GeoDataFrame(
    geometry=[aoi],
    crs=gdf.crs
).to_crs(TARGET_CRS)

aoi = aoi_gdf.geometry.iloc[0]

if aoi.is_empty:
    raise ValueError(
        "Die resultierende AOI ist leer!"
    )


# ============================================================
# 8. BOUNDING BOX UND RASTERGRÖSSE
# ============================================================

minx, miny, maxx, maxy = aoi.bounds

minx = math.floor(
    minx / RESOLUTION
) * RESOLUTION

miny = math.floor(
    miny / RESOLUTION
) * RESOLUTION

maxx = math.ceil(
    maxx / RESOLUTION
) * RESOLUTION

maxy = math.ceil(
    maxy / RESOLUTION
) * RESOLUTION

width = int(
    round((maxx - minx) / RESOLUTION)
)

height = int(
    round((maxy - miny) / RESOLUTION)
)

logger.info(
    "Rastergröße: %s x %s Pixel",
    width,
    height
)

if width <= 0 or height <= 0:
    raise ValueError(
        "Ungültige Rastergröße!"
    )

if width > MAX_PIXELS or height > MAX_PIXELS:
    raise ValueError(
        f"AOI zu groß: {width} x {height}. "
        f"Maximal erlaubt: {MAX_PIXELS} Pixel pro Dimension."
    )

epsg = int(
    TARGET_CRS.split(":")[1]
)

bbox = BBox(
    bbox=(minx, miny, maxx, maxy),
    crs=CRS(epsg)
)

size = (width, height)


# ============================================================
# 9. DOWNLOAD-FUNKTION
# ============================================================

def download_clms(product_name, product):

    logger.info(
        "========================================"
    )

    logger.info(
        "Produkt: %s | Jahr: %s",
        product_name,
        YEAR
    )

    logger.info(
        "Starte Sentinel Hub Anfrage..."
    )

    collection = DataCollection.define_byoc(
        collection_id=product["collection"]
    )

    band = product["band"]

    sample_type = product["sample_type"]

    dtype = product["dtype"]

    nodata = product["nodata"]

    # Evalscript
    evalscript = f"""
    //VERSION=3

    function setup() {{
        return {{
            input: [{{
                bands: ["{band}"]
            }}],

            output: {{
                bands: 1,
                sampleType: "{sample_type}"
            }}
        }};
    }}

    function evaluatePixel(sample) {{
        return [sample.{band}];
    }}
    """

    # Sentinel Hub Request
    request = SentinelHubRequest(

        evalscript=evalscript,

        input_data=[
            SentinelHubRequest.input_data(
                data_collection=collection,
                time_interval=(
                    f"{YEAR}-01-01",
                    f"{YEAR}-12-31"
                )
            )
        ],

        responses=[
            SentinelHubRequest.output_response(
                "default",
                MimeType.TIFF
            )
        ],

        bbox=bbox,
        size=size,

        config=config
    )

    # Download
    result = request.get_data()

    if not result:
        raise RuntimeError(
            f"Keine Daten für {product_name} erhalten."
        )

    image = result[0]

    if image.ndim == 3:
        image = image[:, :, 0]

    if image.shape != (height, width):
        raise ValueError(
            f"Unerwartete Rastergröße für {product_name}: "
            f"{image.shape}"
        )

    # ========================================================
    # 10. AUSGABEPFADE
    # ========================================================

    product_dir = os.path.join(
        OUTPUT_DIR,
        product_name
    )

    os.makedirs(
        product_dir,
        exist_ok=True
    )

    temp_file = os.path.join(
        product_dir,
        f"temp_{YEAR}.tif"
    )

    output_file = os.path.join(
        product_dir,
        f"{product_name}_{YEAR}_{FILENAME_SUFFIX}.tif"
    )

    # ========================================================
    # 11. RASTER ERSTELLEN
    # ========================================================

    transform = from_bounds(
        minx,
        miny,
        maxx,
        maxy,
        width,
        height
    )

    profile = {
        "driver": "GTiff",
        "height": height,
        "width": width,
        "count": 1,
        "dtype": dtype,
        "crs": TARGET_CRS,
        "transform": transform,
        "nodata": nodata,
        "compress": "lzw"
    }

    try:

        with rasterio.open(
            temp_file,
            "w",
            **profile
        ) as dst:

            dst.write(
                image.astype(dtype),
                1
            )

        # ====================================================
        # 12. GEOJSON ZUSCHNITT
        # ====================================================

        logger.info(
            "Schneide %s auf AOI zu...",
            product_name
        )

        with rasterio.open(temp_file) as src:

            geometries = [
                aoi.__geo_interface__
            ]

            clipped, clipped_transform = mask(
                src,
                geometries,
                crop=True,
                nodata=nodata
            )

            output_profile = src.profile.copy()

            output_profile.update({
                "height": clipped.shape[1],
                "width": clipped.shape[2],
                "transform": clipped_transform,
                "compress": "lzw"
            })

            with rasterio.open(
                output_file,
                "w",
                **output_profile
            ) as dst:

                dst.write(clipped)

        logger.info(
            "Gespeichert: %s",
            output_file
        )

    finally:

        if CLEANUP and os.path.exists(temp_file):
            os.remove(temp_file)

    return output_file


# ============================================================
# 13. ALLE PRODUKTE HERUNTERLADEN
# ============================================================
def main():
    logger.info(
        "Starte CLMS-Download für %s",
        YEAR
    )

    logger.info(
        "Aktivierte Produkte: %s",
        list(PRODUCTS.keys())
    )

    success_count = 0
    error_count = 0

    for name, product in PRODUCTS.items():

        try:

            download_clms(
                name,
                product
            )

            success_count += 1

        except Exception:

            error_count += 1

            logger.exception(
                "Fehler beim Download von %s",
                name
            )


    # ============================================================
    # 14. ZUSAMMENFASSUNG
    # ============================================================

    logger.info(
        "========================================"
    )

    logger.info(
        "CLMS DOWNLOAD ABGESCHLOSSEN"
    )

    logger.info(
        "Erfolgreich: %s",
        success_count
    )

    logger.info(
        "Fehler: %s",
        error_count
    )

    logger.info(
        "Ausgabeordner: %s",
        OUTPUT_DIR
    )

    logger.info(
        "========================================"
    )

if __name__ == "__main__":
    sys.exit(main())