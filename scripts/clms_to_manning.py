
import os
import yaml
import numpy as np
import rasterio

from pathlib import Path
from pyproj import CRS

from rasterio.warp import reproject, Resampling

def main():
    # ============================================================
    # 1. KONFIGURATION LADEN
    # ============================================================

    CONFIG_FILE = "config/config.yaml"


    def load_config(filename):

        with open(filename, "r", encoding="utf-8") as file:
            return yaml.safe_load(file)


    config = load_config(CONFIG_FILE)


    # ============================================================
    # 2. KONFIGURATIONSPARAMETER
    # ============================================================

    # Ziel-CRS
    TARGET_CRS = config["input"]["target_crs"]

    # DGM-Pfad automatisch zusammensetzen
    DEM_FILE = os.path.join(
        config["processing"]["output_directory"],
        config["processing"]["output_filename"]
    )

    # CLMS-Eingabedaten
    GRA_FILE = config["clms"]["gra"]
    CTY_FILE = config["clms"]["cty"]
    TCD_FILE = config["clms"]["tcd"]

    UA_FILE = config["clms"].get("urban_atlas")

    # Manning-Parameter
    PARAMETERS = config["manning"]["parameters"]

    N_BARE = float(PARAMETERS["bare"])
    N_CROP = float(PARAMETERS["crop"])
    N_GRASS = float(PARAMETERS["grass"])
    N_FOREST = float(PARAMETERS["forest"])

    URBAN_N_BY_CODE = {
        int(code): float(value)
        for code, value in (
            config["manning"].get("urban_n_by_code") or {}
        ).items()
    }

    # Ausgabe
    OUTPUT_CONFIG = config["manning"]["output"]

    OUTPUT_FILE = os.path.join(
        config["processing"]["output_directory"],
        OUTPUT_CONFIG["filename"]
    )

    NODATA = OUTPUT_CONFIG["nodata"]

    OUTPUT_DTYPE = OUTPUT_CONFIG["dtype"]

    # CRS
    TARGET_CRS_OBJ = CRS.from_user_input(TARGET_CRS)

    # Resampling
    RESAMPLING_NAME = config["manning"].get(
        "resampling_method",
        "nearest"
    )

    RESAMPLING = getattr(
        Resampling,
        RESAMPLING_NAME
    )

    # Logging
    VERBOSE = config.get("logging", {}).get("verbose", True)


    # ============================================================
    # 3. LOGGING
    # ============================================================

    def log(message):

        if VERBOSE:
            print(message)


    # ============================================================
    # 4. EINGABEDATEIEN PRÜFEN
    # ============================================================

    INPUT_FILES = [
        DEM_FILE,
        GRA_FILE,
        CTY_FILE,
        TCD_FILE
    ]

    if UA_FILE is not None:
        INPUT_FILES.append(UA_FILE)


    for filename in INPUT_FILES:

        if not os.path.isfile(filename):

            raise FileNotFoundError(
                f"Eingabedatei nicht gefunden: {filename}"
            )


    # ============================================================
    # 5. CRS-PRÜFUNG
    # ============================================================

    def get_horizontal_crs(dataset):

        if dataset.crs is None:
            raise ValueError(
                f"Raster besitzt kein CRS: {dataset.name}"
            )

        raster_crs = CRS.from_wkt(
            dataset.crs.to_wkt()
        )

        if raster_crs.is_compound:

            horizontal_crs = raster_crs.sub_crs_list[0]

        else:

            horizontal_crs = raster_crs

        return horizontal_crs


    # ============================================================
    # 6. RASTER AUSRICHTEN
    # ============================================================

    def read_aligned(filename, reference, dtype=np.float32):

        """
        Projiziert ein Eingaberaster auf das exakte
        Rastergitter des Referenzrasters.

        Klassendaten werden mit Nearest Neighbor übertragen.
        """

        with rasterio.open(filename) as src:

            if src.crs is None:
                raise ValueError(
                    f"Raster besitzt kein CRS: {filename}"
                )

            data = np.zeros(
                (reference.height, reference.width),
                dtype=dtype
            )

            valid = np.zeros(
                (reference.height, reference.width),
                dtype=np.uint8
            )

            # Rasterdaten übertragen
            reproject(

                source=rasterio.band(src, 1),

                destination=data,

                src_transform=src.transform,
                src_crs=src.crs,
                src_nodata=src.nodata,

                dst_transform=reference.transform,
                dst_crs=TARGET_CRS,
                dst_nodata=0,

                resampling=RESAMPLING
            )

            # Gültigkeitsmaske übertragen
            reproject(

                source=src.read_masks(1),

                destination=valid,

                src_transform=src.transform,
                src_crs=src.crs,

                dst_transform=reference.transform,
                dst_crs=TARGET_CRS,

                src_nodata=0,
                dst_nodata=0,

                resampling=Resampling.nearest
            )

            return data, valid > 0


    # ============================================================
    # 7. DGM ALS REFERENZRASTER
    # ============================================================

    log("\n===================================")
    log("MANNING-N RASTER VERARBEITUNG")
    log("===================================")

    with rasterio.open(DEM_FILE) as dem:

        dem_crs = get_horizontal_crs(dem)

        # Horizontales CRS prüfen
        if dem_crs != TARGET_CRS_OBJ:

            raise ValueError(
                f"Das horizontale CRS des DGM ist "
                f"{dem_crs.to_string()} statt "
                f"{TARGET_CRS}."
            )

        # Rastergeometrie übernehmen
        profile = dem.profile.copy()

        dem_transform = dem.transform

        dem_resolution = dem.res

        dem_width = dem.width

        dem_height = dem.height

        dem_bounds = dem.bounds

        dem_valid = dem.read_masks(1) > 0

        log("\nReferenzraster:")
        log(f"Datei: {DEM_FILE}")
        log(f"CRS: {dem_crs.to_string()}")
        log(f"Pixelgröße: {dem_resolution}")
        log(f"Breite: {dem_width}")
        log(f"Höhe: {dem_height}")
        log(f"Bounds: {dem_bounds}")

        # ========================================================
        # 8. CLMS RASTER LADEN
        # ========================================================

        log("\nLade CLMS-Raster...")

        gra, gra_valid = read_aligned(
            GRA_FILE,
            dem
        )

        cty, cty_valid = read_aligned(
            CTY_FILE,
            dem
        )

        tcd, tcd_valid = read_aligned(
            TCD_FILE,
            dem
        )

        # Optional Urban Atlas
        if UA_FILE is not None:

            log("Lade Urban Atlas...")

            ua, ua_valid = read_aligned(
                UA_FILE,
                dem
            )

        else:

            ua = None
            ua_valid = None

        # ========================================================
        # 9. GRUNDKLASSIFIKATION
        # ========================================================

        log("Erstelle Grundklassifikation...")

        # Gültiges Gebiet:
        # DGM und GRA müssen gültige Daten enthalten.
        valid = (
            dem_valid &
            gra_valid
        )

        # Grundwert: offener Boden
        roughness = np.full(
            (dem_height, dem_width),
            N_BARE,
            dtype=np.float32
        )

        # Ackerflächen
        crop_present = (
            cty_valid &
            (cty > 0) &
            (cty < 65535)
        )

        roughness[
            valid & crop_present
        ] = N_CROP

        # Grasland
        grass_present = (
            gra_valid &
            (gra == 1)
        )

        roughness[
            valid & grass_present
        ] = N_GRASS

        # ========================================================
        # 10. TREE COVER DENSITY
        # ========================================================

        log("Berechne Baumkronenbedeckung...")

        tree_valid = (
            tcd_valid &
            (tcd >= 0) &
            (tcd <= 100)
        )

        tree_fraction = np.clip(
            tcd / 100.0,
            0.0,
            1.0
        )

        base = roughness.copy()

        mask = (
            valid &
            tree_valid
        )

        roughness[mask] = (
            (1.0 - tree_fraction[mask])
            * base[mask]
            +
            tree_fraction[mask]
            * N_FOREST
        )

        # ========================================================
        # 11. URBAN ATLAS
        # ========================================================

        if ua is not None:

            log("Verarbeite Urban Atlas...")

            for class_code, n_value in URBAN_N_BY_CODE.items():

                urban_class = (
                    valid &
                    ua_valid &
                    (ua == class_code)
                )

                roughness[urban_class] = n_value

        # ========================================================
        # 12. NODATA
        # ========================================================

        log("Setze NoData-Werte...")

        roughness[~valid] = NODATA

        # ========================================================
        # 13. AUSGABE-PROFIL
        # ========================================================

        profile.update({

            "driver": "GTiff",

            "crs": rasterio.crs.CRS.from_user_input(
                TARGET_CRS
            ),

            "transform": dem_transform,

            "width": dem_width,

            "height": dem_height,

            "dtype": OUTPUT_DTYPE,

            "count": 1,

            "nodata": NODATA,

            "compress": OUTPUT_CONFIG["compress"],

            "predictor": OUTPUT_CONFIG["predictor"],

            "tiled": OUTPUT_CONFIG["tiled"],

            "blockxsize": OUTPUT_CONFIG["block_size"],

            "blockysize": OUTPUT_CONFIG["block_size"],

            "BIGTIFF": OUTPUT_CONFIG["bigtiff"]

        })

        # ========================================================
        # 14. GEOTIFF SPEICHERN
        # ========================================================

        os.makedirs(
            os.path.dirname(OUTPUT_FILE),
            exist_ok=True
        )

        log("\nSpeichere Manning-n-Raster...")

        with rasterio.open(
            OUTPUT_FILE,
            "w",
            **profile
        ) as dst:

            dst.write(
                roughness.astype(OUTPUT_DTYPE),
                1
            )

        # ========================================================
        # 15. STATISTIKEN
        # ========================================================

        valid_pixels = roughness != NODATA

        values = roughness[valid_pixels]

        log("\n===================================")
        log("MANNING-N RASTER ERSTELLT")
        log("===================================")

        log(f"Datei: {OUTPUT_FILE}")

        log(f"CRS: {TARGET_CRS}")

        log(f"Pixelgröße: {dem_resolution}")

        log(f"Rastergröße: {dem_width} x {dem_height}")

        log(f"Gültige Pixel: {len(values)}")

        if len(values) > 0:

            log(f"Minimum: {np.min(values)}")

            log(f"Maximum: {np.max(values)}")

            log(f"Mittelwert: {np.mean(values):.4f}")

        log(f"Pixel mit Grasland: {np.sum(grass_present & valid)}")

        log(f"Pixel mit Crop: {np.sum(crop_present & valid)}")

        log(f"Pixel mit TCD: {np.sum(tree_valid & valid)}")

        log(f"NoData: {np.sum(~valid)}")

        log("===================================")


    # ============================================================
    # 16. ABSCHLIESSENDE RASTERKONTROLLE
    # ============================================================

    with rasterio.open(DEM_FILE) as dem, \
        rasterio.open(OUTPUT_FILE) as result:

        assert result.crs.to_epsg() == 25832

        assert result.transform == dem.transform

        assert result.width == dem.width

        assert result.height == dem.height

        assert result.bounds == dem.bounds

        assert result.res == dem.res

        log("\nRasterprüfung erfolgreich!")

        log(f"CRS: {result.crs}")

        log(f"Pixelgröße: {result.res}")

        log(f"Bounds: {result.bounds}")

        log(
            f"Rastergröße: "
            f"{result.width} x {result.height}"
        )

        log(
            "Manning-n und DGM stimmen "
            "geometrisch exakt überein."
        )

if __name__ == "__main__":
    sys.exit(main())