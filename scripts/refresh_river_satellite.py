"""Daily satellite collector: python scripts/refresh_river_satellite.py [--force]."""
import argparse
import json
from pathlib import Path
import sys

sys.path.insert(0,str(Path(__file__).resolve().parents[1]))
from okno.river_satellite import SatelliteService,points

parser=argparse.ArgumentParser(description=__doc__)
parser.add_argument('--force',action='store_true',help='check even if the last attempt was under 24 hours ago')
parser.add_argument('--point',action='append',choices=list(points()),help='only this point; may be repeated')
parser.add_argument('--directory',help='runtime cache directory')
args=parser.parse_args()
service=SatelliteService(directory=args.directory)
print(json.dumps(service.refresh(force=args.force,point_ids=args.point),ensure_ascii=False,indent=2))
