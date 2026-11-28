
"""
Automatisierter DGM1-Download für Rheinland-Pfalz.

Funktionen:
- YAML-Konfiguration
- Polygonbasierte Kachelauswahl
- GeoJSON, Shapefile und GeoPackage
- Automatischer Download einzelner GeoTIFF-Kacheln
- Neueste verfügbare Version je Kachel
- Wiederholung fehlgeschlagener Downloads
- Überspringen vorhandener Dateien
- CSV-Downloadprotokoll

Die Rasterdaten werden nicht verändert oder zusammengeführt.
"""

import argparse
import csv
import logging
import re
import sys
import time

from pathlib import Path
from html.parser import HTMLParser
from urllib.parse import urljoin, urlsplit
from shapely.geometry import box

import geopandas as gpd
import requests
import yaml


# ============================================================
# PROJEKTPFADE
# ============================================================

PROJECT_ROOT = Path(__file__).resolve().parents[1]

DEFAULT_CONFIG = PROJECT_ROOT / "config" / "config.yaml"

# Dateinamensschema:
# dgm1_32_294_5548_1_rp_2025.tif
TILE_PATTERN = re.compile(
    r"^dgm1_32_(\d+)_(\d+)_1_rp_(\d{4})\.tif$",
    re.IGNORECASE
)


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

    if not config_path.exists():
        raise FileNotFoundError(
            f"Konfigurationsdatei nicht gefunden: {config_path}"
        )

    with open(config_path, "r", encoding="utf-8") as file:
        config = yaml.safe_load(file)

    if not isinstance(config, dict):
        raise ValueError("Ungültige YAML-Konfiguration.")

    return config


def resolve_path(path):

    path = Path(path)

    if not path.is_absolute():
        path = PROJECT_ROOT / path

    return path


# ============================================================
# HTML-DATEILISTE
# ============================================================

class LinkParser(HTMLParser):

    def __init__(self):
        super().__init__()
        self.links = []

    def handle_starttag(self, tag, attrs):

        if tag.lower() != "a":
            return

        for key, value in attrs:

            if key.lower() == "href" and value:
                self.links.append(value)


def get_file_list(base_url, timeout):

    logging.info("Rufe DGM1-Dateiverzeichnis auf ...")

    response = requests.get(
        base_url,
        timeout=timeout
    )

    response.raise_for_status()

    parser = LinkParser()
    parser.feed(response.text)

    base = urlsplit(base_url)

    tiles = {}

    for link in parser.links:

        url = urljoin(base_url, link)
        parsed = urlsplit(url)

        # Nur Dateien vom konfigurierten Server akzeptieren
        if (
            parsed.scheme not in ("http", "https")
            or parsed.netloc != base.netloc
            or not parsed.path.startswith(base.path)
        ):
            continue

        filename = Path(parsed.path).name

        match = TILE_PATTERN.fullmatch(filename)

        if not match:
            continue

        east = int(match.group(1))
        north = int(match.group(2))
        year = int(match.group(3))

        tile_id = (east, north)

        tile = {
            "filename": filename,
            "url": url,
            "east": east,
            "north": north,
            "year": year
        }

        # Nur den neuesten Jahrgang pro Kachel behalten
        if (
            tile_id not in tiles
            or year > tiles[tile_id]["year"]
        ):
            tiles[tile_id] = tile

    result = list(tiles.values())

    if not result:
        raise RuntimeError(
            "Keine DGM1-Kacheln gefunden. "
            "Bitte Dateiserver und Dateinamensschema prüfen."
        )

    logging.info(
        "%s unterschiedliche DGM1-Kacheln gefunden.",
        len(result)
    )

    return result


# ============================================================
# POLYGON LADEN
# ============================================================

def load_polygon(polygon_path, target_crs):

    polygon_path = resolve_path(polygon_path)

    if not polygon_path.exists():
        raise FileNotFoundError(
            f"Polygondatei nicht gefunden: {polygon_path}"
        )

    logging.info("Lade Polygon: %s", polygon_path)

    gdf = gpd.read_file(polygon_path)

    if gdf.empty:
        raise ValueError("Die Polygondatei ist leer.")

    if gdf.crs is None:
        raise ValueError(
            "Das Polygon besitzt kein definiertes CRS."
        )

    gdf = gdf.to_crs(target_crs)

    geometries = [
        geom for geom in gdf.geometry
        if geom is not None and not geom.is_empty
    ]

    if not geometries:
        raise ValueError("Keine gültigen Geometrien vorhanden.")

    polygon = gpd.GeoSeries(
        geometries,
        crs=target_crs
    ).union_all()

    if not polygon.is_valid:
        polygon = polygon.make_valid()

    if polygon.is_empty:
        raise ValueError("Das Polygon ist ungültig oder leer.")

    if polygon.geom_type not in ("Polygon", "MultiPolygon"):
        raise ValueError(
            "Die Eingabe muss ein Polygon oder MultiPolygon sein."
        )

    logging.info("Polygon erfolgreich geladen.")
    logging.info("Ziel-CRS: %s", target_crs)

    return polygon


# ============================================================
# KACHELN AUSWÄHLEN
# ============================================================

def select_tiles(tiles, polygon):

    logging.info("Prüfe räumliche Überschneidungen ...")

    selected = []

    for tile in tiles:

        # Dateinamen enthalten die Kachelindizes
        # in Kilometerkoordinaten (UTM32).

        east = tile["east"] * 1000
        north = tile["north"] * 1000

        tile_geometry = box(
            east,
            north,
            east + 1000,
            north + 1000
        )

        if polygon.intersects(tile_geometry):
            selected.append(tile)

    logging.info(
        "%s passende Kacheln gefunden.",
        len(selected)
    )

    return selected


# ============================================================
# TIFF-VALIDIERUNG
# ============================================================

def is_valid_tiff(path):

    try:

        if not path.exists() or path.stat().st_size < 4:
            return False

        with open(path, "rb") as file:
            header = file.read(4)

        return header in (
            b"II*\x00",
            b"MM\x00*",
            b"II+\x00",
            b"MM\x00+"
        )

    except OSError:
        return False


# ============================================================
# EINZELNE KACHEL HERUNTERLADEN
# ============================================================

def download_tile(
    session,
    tile,
    output_dir,
    timeout,
    retries,
    delay,
    chunk_size,
    skip_existing
):

    filename = tile["filename"]

    output_path = output_dir / filename
    temp_path = output_dir / (filename + ".part")

    if skip_existing and is_valid_tiff(output_path):

        logging.info("[VORHANDEN] %s", filename)
        return "vorhanden"

    for attempt in range(1, retries + 1):

        try:

            logging.info(
                "[DOWNLOAD %s/%s] %s",
                attempt,
                retries,
                filename
            )

            with session.get(
                tile["url"],
                stream=True,
                timeout=timeout
            ) as response:

                response.raise_for_status()

                with open(temp_path, "wb") as file:

                    for chunk in response.iter_content(
                        chunk_size=chunk_size
                    ):

                        if chunk:
                            file.write(chunk)

            if not is_valid_tiff(temp_path):
                raise ValueError(
                    "Heruntergeladene Datei ist kein gültiges TIFF."
                )

            # Erst nach erfolgreicher Prüfung finalisieren
            temp_path.replace(output_path)

            logging.info("[OK] %s", filename)

            return "heruntergeladen"

        except Exception as error:

            logging.warning(
                "[FEHLER] %s: %s",
                filename,
                error
            )

            if temp_path.exists():
                temp_path.unlink()

            if attempt < retries:
                time.sleep(2 * attempt)

    return "fehlgeschlagen"


# ============================================================
# DOWNLOAD-PROTOKOLL
# ============================================================

def write_manifest(results, manifest_path):

    manifest_path.parent.mkdir(
        parents=True,
        exist_ok=True
    )

    with open(
        manifest_path,
        "w",
        newline="",
        encoding="utf-8-sig"
    ) as file:

        writer = csv.DictWriter(
            file,
            fieldnames=[
                "filename",
                "year",
                "url",
                "status"
            ],
            delimiter=";"
        )

        writer.writeheader()
        writer.writerows(results)

    logging.info("Downloadprotokoll gespeichert: %s", manifest_path)


# ============================================================
# HAUPTPROGRAMM
# ============================================================

def main():

    argument_parser = argparse.ArgumentParser(
        description="Automatisierter DGM1-Download"
    )

    argument_parser.add_argument(
        "--config",
        default=str(DEFAULT_CONFIG),
        help="Pfad zur YAML-Konfiguration"
    )

    args = argument_parser.parse_args()

    config = load_config(args.config)

    setup_logging(
        config.get("logging", {}).get("verbose", True)
    )

    source = config["source"]
    input_config = config["input"]
    output_config = config["output"]
    download_config = config["download"]

    base_url = source["url"]
    target_crs = input_config.get(
        "target_crs",
        "EPSG:25832"
    )

    timeout = int(download_config.get("timeout", 120))
    retries = int(download_config.get("retries", 3))
    delay = float(download_config.get("delay", 0.3))
    chunk_size = int(
        download_config.get("chunk_size", 1048576)
    )
    skip_existing = download_config.get(
        "skip_existing", True
    )

    output_dir = resolve_path(
        output_config["directory"]
    )

    output_dir.mkdir(
        parents=True,
        exist_ok=True
    )

    manifest_path = (
        output_dir / output_config.get(
            "manifest",
            "download_manifest.csv"
        )
    )

    try:

        # 1. Polygon laden
        polygon = load_polygon(
            input_config["polygon"],
            target_crs
        )

        # 2. Verfügbare Kacheln ermitteln
        tiles = get_file_list(
            base_url,
            timeout
        )

        # 3. Räumliche Auswahl
        selected_tiles = select_tiles(
            tiles,
            polygon
        )

        if not selected_tiles:
            logging.warning("Keine passenden Kacheln gefunden.")
            return 1

        # 4. Download
        results = []

        with requests.Session() as session:

            session.headers.update({
                "User-Agent": "DGM1-OpenData-Downloader/1.0"
            })

            for index, tile in enumerate(
                selected_tiles,
                start=1
            ):

                logging.info(
                    "Kachel %s von %s",
                    index,
                    len(selected_tiles)
                )

                status = download_tile(
                    session=session,
                    tile=tile,
                    output_dir=output_dir,
                    timeout=timeout,
                    retries=retries,
                    delay=delay,
                    chunk_size=chunk_size,
                    skip_existing=skip_existing
                )

                results.append({
                    "filename": tile["filename"],
                    "year": tile["year"],
                    "url": tile["url"],
                    "status": status
                })

                time.sleep(delay)

        # 5. Protokoll
        write_manifest(
            results,
            manifest_path
        )

        # 6. Zusammenfassung
        downloaded = sum(
            r["status"] == "heruntergeladen"
            for r in results
        )

        existing = sum(
            r["status"] == "vorhanden"
            for r in results
        )

        failed = sum(
            r["status"] == "fehlgeschlagen"
            for r in results
        )

        logging.info("=" * 50)
        logging.info("DOWNLOAD ABGESCHLOSSEN")
        logging.info("=" * 50)
        logging.info("Ausgewählte Kacheln: %s", len(results))
        logging.info("Neu heruntergeladen: %s", downloaded)
        logging.info("Bereits vorhanden: %s", existing)
        logging.info("Fehlgeschlagen: %s", failed)
        logging.info("Ausgabe: %s", output_dir)

        return 1 if failed else 0

    except Exception:

        logging.exception("Das Programm wurde abgebrochen.")
        return 1


if __name__ == "__main__":
    sys.exit(main())

