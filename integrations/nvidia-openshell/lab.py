"""Interlock and NVIDIA OpenShell together, on this computer, with a synthetic plant.

    python integrations/nvidia-openshell/lab.py doctor      is everything here that the lab needs?
    python integrations/nvidia-openshell/lab.py up          start a kind cluster of its own, and everything in it
    python integrations/nvidia-openshell/lab.py demo        the five-minute walkthrough
    python integrations/nvidia-openshell/lab.py test        the acceptance tests, against the real OpenShell
    python integrations/nvidia-openshell/lab.py benchmark   the same calls outside and inside OpenShell
    python integrations/nvidia-openshell/lab.py status      what is running
    python integrations/nvidia-openshell/lab.py down        delete that cluster and nothing else

Exit codes: 0 all good, 1 something failed, 2 the lab could not be checked at all.
"""

import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))


def main() -> int:
    if len(sys.argv) != 2:
        print(__doc__)
        return 2
    command = sys.argv[1]
    from scripts import cluster
    from scripts.kit import Problem
    try:
        if command == "doctor":
            return 0 if cluster.doctor() else 2
        if command == "up":
            if not cluster.doctor():
                print("not started: something is missing")
                return 2
            cluster.up()
        elif command == "status":
            return 0 if cluster.status() else 2
        elif command == "down":
            cluster.down()
        elif command == "demo":
            from scripts import demo
            return demo.main()
        elif command == "test":
            from scripts import acceptance
            return acceptance.main()
        elif command == "benchmark":
            from scripts import benchmark
            return benchmark.main()
        else:
            print(__doc__)
            return 2
    except Problem as problem:
        print(f"error: {problem}", file=sys.stderr)
        return 2
    return 0


if __name__ == "__main__":
    sys.exit(main())
