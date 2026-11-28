
#!/bin/bash

cd "$(dirname "$0")" || exit 1

echo "====================================="
echo "DGM1 Download"
echo "====================================="

if [ ! -d "venv" ]; then
    echo "Erstelle virtuelle Umgebung..."
    python3 -m venv venv || exit 1
fi

source venv/bin/activate

echo "Installiere Abhängigkeiten..."
python -m pip install -r requirements.txt || exit 1

echo "Starte DGM1 Download..."
python scripts/download_dgm1.py

exit_code=$?

deactivate

exit $exit_code

