import sys
from pathlib import Path

import uvicorn

if __package__ in (None, ""):
    src_dir = str(Path(__file__).resolve().parents[1])
    if src_dir not in sys.path:
        sys.path.insert(0, src_dir)

from pseudovoice.config import settings


def main() -> None:
    uvicorn.run("pseudovoice.server:app", host=settings.HOST, port=settings.PORT)


if __name__ == "__main__":
    main()
