"""Run once from cron, or let map_server's daily worker do the same work."""
import json
from pathlib import Path
import sys

sys.path.insert(0,str(Path(__file__).resolve().parents[1]))
from okno.winter_refresh import update

if __name__=='__main__':
    print(json.dumps(update(),ensure_ascii=False))
