"""Optional Linux profile. Run once per resolution in a fresh process."""
import argparse
import resource
import sys
import tempfile
import threading
import time
from pathlib import Path

sys.path.insert(0,str(Path(__file__).resolve().parents[1]))
from test_change_stream import pair
from bank.observations import Budget, changes


def peak():
    return round(resource.getrusage(resource.RUSAGE_SELF).ru_maxrss/1024,1)


def main():
    parser=argparse.ArgumentParser()
    parser.add_argument("--side",type=int,choices=[224,448,768],default=448)
    args=parser.parse_args()
    with tempfile.TemporaryDirectory() as tmp:
        rows=pair(Path(tmp))
        windows={}
        def report(state):
            if state["phase"]=="read":
                windows[state["image"]]=state["windows"]
        baseline=peak()
        start=time.perf_counter()
        result=changes(rows,dict(side=args.side),Budget(threading.Event()),report)
        seconds=time.perf_counter()-start
        assert result["common"]==args.side**2//2
        print(dict(side=args.side,seconds=round(seconds,3),peakBeforeMiB=baseline,
                   peakMiB=peak(),windows=windows,common=result["common"]))


if __name__=="__main__":
    main()
