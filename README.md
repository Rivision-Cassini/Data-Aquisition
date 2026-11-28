
# DGM1 Downloader

Automatisierter Download von DGM1-Daten
für frei definierte Gebiete in Rheinland-Pfalz.

## Voraussetzungen

- Python 3.11 oder neuer
- Git
- Internetverbindung

## Installation

Repository klonen:

    git clone <REPOSITORY-URL>

In den Projektordner wechseln:

    cd DGM1_Download

### Windows

    python -m venv venv
    venv\Scripts\activate
    pip install -r requirements.txt

### Linux / macOS

    python3 -m venv venv
    source venv/bin/activate
    pip install -r requirements.txt

## Eingabedaten

Polygondatei unter folgendem Pfad ablegen:

    data/input/gebiet.geojson

Unterstützte Formate:
- GeoJSON
- Shapefile
- GeoPackage

Die Eingabedatei muss ein definiertes CRS besitzen.

## Konfiguration

Die Einstellungen befinden sich in:

    config/config.yaml

Dort können Datenquelle, Polygon, Ausgabeordner
und Downloadparameter angepasst werden.

## Programm starten

### Windows

    run.bat

### Linux / macOS

    chmod +x run.sh
    ./run.sh

Alternativ direkt:

    python scripts/download_dgm1.py

## Ausgabe

Die heruntergeladenen GeoTIFF-Kacheln befinden sich in:

    data/output/DGM1/

Zusätzlich wird ein Downloadprotokoll erstellt:

    data/output/DGM1/download_manifest.csv

## Datenquelle

GeoBasis-DE / LVermGeoRP

https://geobasis-rlp.de/

Datenlizenz Deutschland – Namensnennung 2.0.

## Verarbeitung

Das Programm lädt vollständige DGM1-Kacheln
herunter, die das Eingabepolygon schneiden.

Die Rasterdaten werden nicht verändert,
zugeschnitten oder zusammengeführt.

