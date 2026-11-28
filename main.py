import sys

from scripts import download_dgm1
from scripts import merge_clip_dgm
from scripts import download_clms
from scripts import clms_to_manning


def main():
    download_dgm1
    merge_clip_dgm
    download_clms
    clms_to_manning
    return

if __name__ == "__main__":
    sys.exit(main())