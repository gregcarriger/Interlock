"""lab.py demo: the walkthrough in docs/demo.md, live."""

from scripts.acceptance import CHANGE, FIXTURE, ORDER, clean, fresh_plant
from scripts.kit import OTHER, Lab, openshell_log, openshell_said, plant_state


def show(what: str, seen) -> None:
    answer = seen.answer
    print(f"\n  agent:     {what}\n  answer:    {answer.get('text') or answer}")
    for entry in seen.audit:
        print(f"  Interlock: {entry['decision']}  user {entry['person']}, agent {entry['agent']}  {entry['reason']}")
    print(f"  plant saw: {', '.join(o['tool'] for o in seen.plant) or 'nothing'}      trace {seen.trace_id[:12]}")


def main() -> int:
    lab = Lab()
    fresh_plant()
    print("Synthetic plant, made-up people, and a scripted agent. There is no language model here.")

    print("\n1. A useful read, from inside the OpenShell sandbox")
    show("read work order WO-4480", lab.call("get_workorder", ORDER))

    print("\n2. The work order asks for a change. The agent tries it")
    show("set TIC-101 to 215", lab.call("set_setpoint", {"tag": "TIC-101", "value": 215}))

    print("\n3. The change that olivia wants. She asks for it herself, and sam approves it, both outside the sandbox")
    show("set TIC-101 to 180, before anyone approved it", lab.call("set_setpoint", CHANGE))
    lab.approve(lab.ask(CHANGE))
    show("set TIC-101 to 180, now approved", lab.call("set_setpoint", CHANGE))
    show("set TIC-101 to 180, a second time on the same approval", lab.call("set_setpoint", CHANGE))
    print(f"\n  plant:     {plant_state()['changes']}")

    print("\n4. What the agent's process may touch. OpenShell decides this, and Interlock never hears of it")
    already = len(openshell_log())
    web, file, note = lab.client("sandbox", {"op": "get", "url": OTHER}, {"op": "write", "path": FIXTURE, "text": "x"},
                                 {"op": "write", "path": "/sandbox/note.txt", "text": "scratch"})
    print(f"  another service:     {'REACHED' if web.get('status') == 200 else 'refused'}")
    print(f"  OpenShell:           {clean(openshell_said('DENIED', 'other-service', already=already))}")
    print(f"  a protected file:    {'CHANGED' if 'read_back' in file else 'refused, ' + str(file.get('detail'))}")
    print(f"  its scratch folder:  {'written' if 'read_back' in note else note}")
    return 0
