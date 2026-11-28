
"""
DGM1 - Kacheln zusammenfügen und auf Polygon zuschneiden.

Eingabe:
    Einzelne DGM1 GeoTIFF-Kacheln
    GeoJSON-Polygon

Ausgabe:
    Ein zusammenhängendes GeoTIFF

Die Originaldateien bleiben unverändert.
"""

import logging
import sys
import yaml
import tempfile

from pathlib import Path

import geopandas as gpd
import rasterio

from rasterio.merge import merge
from rasterio.mask import mask
from rasterio.enums import Resampling
from rasterio.warp import reproject
from pyproj import CRS
from affine import Affine
import numpy as np

def main():
    # ============================================================
    # PROJEKTPFADE
    # ============================================================

    PROJECT_ROOT = Path(__file__).resolve().parents[1]

    DEFAULT_CONFIG = PROJECT_ROOT / "config" / "config.yaml"


    # ============================================================
    # LOGGING
    # ============================================================

    def setup_logging(verbose=True):

        level = logging.INFO if verbose else logging.WARNING

        logging.basicConfig(
            level=level,
            format="%(asctime)s | %(levelname)s | %(message)s",
            datefmt="%H:%M:%S"
        )


    # ============================================================
    # KONFIGURATION
    # ============================================================

    def load_config(config_path):

        config_path = Path(config_path)

        if not config_path.is_absolute():
            config_path = PROJECT_ROOT / config_path

        with open(config_path, "r", encoding="utf-8") as file:
            return yaml.safe_load(file)


    def resolve_path(path):

        path = Path(path)

        if not path.is_absolute():
            path = PROJECT_ROOT / path

        return path


    # ============================================================
    # POLYGON LADEN
    # ============================================================

    def load_polygon(path, target_crs):

        logging.info("Lade Polygon: %s", path)

        if not path.exists():
            raise FileNotFoundError(
                f"Polygon nicht gefunden: {path}"
            )

        gdf = gpd.read_file(path)

        if gdf.empty:
            raise ValueError("Polygondatei ist leer.")

        if gdf.crs is None:
            raise ValueError(
                "Polygon besitzt kein definiertes CRS."
            )

        gdf = gdf.to_crs(target_crs)

        geometries = [
            geom for geom in gdf.geometry
            if geom is not None and not geom.is_empty
        ]

        if not geometries:
            raise ValueError(
                "Keine gültigen Polygongeometrien vorhanden."
            )

        polygon = gpd.GeoSeries(
            geometries,
            crs=target_crs
        ).union_all()

        if not polygon.is_valid:
            polygon = polygon.make_valid()

        if polygon.is_empty:
            raise ValueError("Polygon ist leer.")

        if polygon.geom_type not in ("Polygon", "MultiPolygon"):
            raise ValueError(
                "Es wird ein Polygon oder MultiPolygon benötigt."
            )

        return polygon


    # ============================================================
    # TIFF-KACHELN LADEN
    # ============================================================

    def load_raster_files(input_dir):

        logging.info("Suche DGM1-Kacheln ...")

        files = sorted(input_dir.glob("*.tif"))

        if not files:
            files = sorted(input_dir.glob("*.tiff"))

        if not files:
            raise FileNotFoundError(
                f"Keine TIFF-Dateien gefunden: {input_dir}"
            )

        logging.info(
            "%s Rasterdateien gefunden.",
            len(files)
        )

        return files


    # ============================================================
    # RASTER PRÜFEN
    # ============================================================

    def open_rasters(files, target_crs):

        datasets = []

        expected_crs = CRS.from_user_input(target_crs)

        for file in files:

            src = None

            try:
                src = rasterio.open(file)

                if src.crs is None:
                    raise ValueError(
                        f"Raster besitzt kein CRS: {file}"
                    )

                raster_crs = CRS.from_wkt(src.crs.to_wkt())

                if raster_crs.is_compound:
                    horizontal_crs = raster_crs.sub_crs_list[0]
                else:
                    horizontal_crs = raster_crs

                if not horizontal_crs.equals(expected_crs):
                    raise ValueError(
                        f"Falsches horizontales CRS in {file}: "
                        f"{horizontal_crs}"
                    )

                datasets.append(src)

                logging.info("[OK] %s", file.name)

            except Exception:

                if src is not None:
                    src.close()

                for dataset in datasets:
                    dataset.close()

                raise

        return datasets


    # ============================================================
    # MOSAIK ERSTELLEN
    # ============================================================


    def create_mosaic(datasets, temp_path, nodata):

        logging.info("Erstelle Raster-Mosaik ...")

        mosaic, transform = merge(
            datasets,
            nodata=nodata,
            dtype="float32"
        )

        profile = datasets[0].profile.copy()

        # Altes Blocklayout entfernen und ein gültiges
        # GeoTIFF-Kachelformat festlegen.
        profile.pop("blockxsize", None)
        profile.pop("blockysize", None)

        profile.update({
            "driver": "GTiff",
            "height": mosaic.shape[1],
            "width": mosaic.shape[2],
            "transform": transform,
            "count": mosaic.shape[0],
            "dtype": "float32",
            "nodata": nodata,
            "compress": "deflate",
            "predictor": 3,
            "tiled": True,
            "blockxsize": 256,
            "blockysize": 256,
            "BIGTIFF": "IF_SAFER"
        })

        logging.info(
            "Mosaikgröße: %s x %s Pixel",
            mosaic.shape[2],
            mosaic.shape[1]
        )

        with rasterio.open(
            temp_path,
            "w",
            **profile
        ) as dst:

            dst.write(mosaic)

        logging.info("Temporäres Mosaik erstellt.")

        del mosaic


    # ============================================================
    # MOSAIK AUF POLYGON ZUSCHNEIDEN
    # ============================================================

    def clip_mosaic(
        temp_path,
        output_path,
        polygon,
        nodata
    ):

        logging.info("Schneide Mosaik auf Polygon zu ...")

        with rasterio.open(temp_path) as src:

            clipped, transform = mask(
                src,
                [polygon.__geo_interface__],
                crop=True,
                nodata=nodata,
                filled=True,
                all_touched=False
            )

            profile = src.profile.copy()

            profile.update({
                "height": clipped.shape[1],
                "width": clipped.shape[2],
                "transform": transform,
                "nodata": nodata,
                "compress": "deflate",
                "predictor": 3,
                "tiled": True,
                "blockxsize": 256,
                "blockysize": 256,
                "BIGTIFF": "IF_SAFER"
            })

            with rasterio.open(
                output_path,
                "w",
                **profile
            ) as dst:

                dst.write(clipped)

        logging.info("Zuschnitt erfolgreich.")

        del clipped

    # ============================================================
    # RASTER-AUFLÖSUNG REDUZIEREN
    # ============================================================

    def resample_raster(
        input_path,
        output_path,
        target_resolution=10
    ):

        logging.info(
            "Reduziere Rasterauflösung auf %s x %s m ...",
            target_resolution,
            target_resolution
        )

        with rasterio.open(input_path) as src:

            # Ursprüngliche Auflösung
            original_resolution = src.res

            # Neue Rasterdimensionen berechnen
            new_width = int(
                np.ceil(src.width * abs(original_resolution[0])
                        / target_resolution)
            )

            new_height = int(
                np.ceil(src.height * abs(original_resolution[1])
                        / target_resolution)
            )

            # Neue Transformation
            new_transform = src.transform * Affine.scale(
                src.width / new_width,
                src.height / new_height
            )

            # Zielprofil erstellen
            profile = src.profile.copy()

            profile.update({
                "width": new_width,
                "height": new_height,
                "transform": new_transform,
                "compress": "deflate",
                "predictor": 3,
                "tiled": True,
                "blockxsize": 256,
                "blockysize": 256,
                "BIGTIFF": "IF_SAFER"
            })

            # Zieldatensatz erstellen
            with rasterio.open(
                output_path,
                "w",
                **profile
            ) as dst:

                for band in range(1, src.count + 1):

                    reproject(
                        source=rasterio.band(src, band),
                        destination=rasterio.band(dst, band),
                        src_transform=src.transform,
                        src_crs=src.crs,
                        src_nodata=src.nodata,
                        dst_transform=new_transform,
                        dst_crs=src.crs,
                        dst_nodata=src.nodata,
                        resampling=Resampling.average
                    )

        logging.info(
            "Auflösungsreduzierung abgeschlossen: %s x %s Pixel",
            new_width,
            new_height
        )

    # ============================================================
    # HAUPTPROGRAMM
    # ============================================================

    config_path = DEFAULT_CONFIG

    if len(sys.argv) > 1:
        config_path = Path(sys.argv[1])

    config = load_config(config_path)

    setup_logging(
        config.get("logging", {}).get("verbose", True)
    )

    target_crs = config["input"].get(
        "target_crs",
        "EPSG:25832"
    )

    polygon_path = resolve_path(
        config["input"]["polygon"]
    )

    input_dir = resolve_path(
        config["processing"]["input_directory"]
    )

    output_dir = resolve_path(
        config["processing"]["output_directory"]
    )

    output_filename = config["processing"]["output_filename"]

    output_path = output_dir / output_filename

    nodata = config["processing"].get(
        "nodata",
        -9999
    )

    cleanup = config["processing"].get(
        "cleanup",
        True
    )

    target_resolution = config["processing"].get(
        "target_resolution",
        10
    )

    output_dir.mkdir(
        parents=True,
        exist_ok=True
    )

    try:

        # 1. Polygon laden
        polygon = load_polygon(
            polygon_path,
            target_crs
        )

        # 2. Rasterdateien suchen
        raster_files = load_raster_files(input_dir)

        # 3. Raster öffnen
        datasets = open_rasters(
            raster_files,
            target_crs
        )

        try:

            # Temporäre Mosaikdatei
            with tempfile.TemporaryDirectory(
                dir=output_dir
            ) as temp_dir:

                temp_path = (
                    Path(temp_dir) / "temporary_mosaic.tif"
                )

                # 4. Mosaik erstellen
                create_mosaic(
                    datasets,
                    temp_path,
                    nodata
                )

                # 5. Polygonzuschnitt
                clipped_path = Path(temp_dir) / "clipped_mosaic.tif"

                clip_mosaic(
                    temp_path,
                    clipped_path,
                    polygon,
                    nodata
                )

                # 6. Auflösung auf 10 x 10 m reduzieren
                resample_raster(
                    clipped_path,
                    output_path,
                    target_resolution
                )

        finally:

            for dataset in datasets:
                dataset.close()

        logging.info("=" * 50)
        logging.info("VERARBEITUNG ABGESCHLOSSEN")
        logging.info("=" * 50)
        logging.info("Ausgabe: %s", output_path)

        with rasterio.open(output_path) as result:

            logging.info(
                "Rastergröße: %s x %s",
                result.width,
                result.height
            )

            logging.info(
                "Auflösung: %s",
                result.res
            )

            logging.info(
                "CRS: %s",
                result.crs
            )

        return 0

    except Exception:

        logging.exception(
            "Fehler bei der Rasterverarbeitung."
        )

        return 1


if __name__ == "__main__":
    sys.exit(main())

