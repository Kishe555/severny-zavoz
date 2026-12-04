"""One read-only refresh cycle for Lena public observations and handling weather.

Schedule this command externally for daily operation. It does not execute
shipments, modify the M1 archive, train weights, or accept a proposed plan.
"""
import json
from pathlib import Path
import sys
sys.path.insert(0,str(Path(__file__).resolve().parents[1]))
from okno.northern_conditions import refresh

if __name__=='__main__':
    result=refresh()
    print(json.dumps(result,ensure_ascii=False,indent=2))
    if result['state'] not in ('ok','busy'):raise SystemExit(1)
