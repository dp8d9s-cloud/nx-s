import sys
from pathlib import Path
sys.path.insert(0, str(Path(__file__).resolve().parent))
from nxweb import serve
serve(Path(__file__).resolve().parent.joinpath("demo.cxp1").read_bytes(), port=8765)
