import sys

from scripts import download_dgm1
from scripts import merge_clip_dgm
from scripts import download_clms
from scripts import clms_to_manning


def main():
    print("1. Downloading DGM1...")
    download_dgm1.main()

    print("2. Merging clips...")
    merge_clip_dgm.main()

    print("3. Downloading CLMS...")
    download_clms.main()

    print("4. Converting CLMS to Manning...")
    clms_to_manning.main()

    print("All scripts completed successfully.")


if __name__ == "__main__":
    sys.exit(main())