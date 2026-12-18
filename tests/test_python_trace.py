"""Boot both instrumented interpreters, sample the live upload and its traceback."""
import pytest
from rp2040_sim.gui.debug_data import trace_profile, python_location
from rp2040_sim.controller import Simulation
from rp2040_sim.images import bootrom
from rp2040_sim.project import Project
from rp2040_sim.repl import PythonTransfer


@pytest.mark.parametrize('board', ['pico', 'pico2'])
def test_python_lines(board):
    try:
        bootrom(board=board)
    except RuntimeError:
        pytest.skip('Requires the corresponding boot ROM')
    sim = Simulation(Project.micropython(board))
    try:
        image, address = trace_profile(sim.project.target)
        sim.load(image)
        transfer = PythonTransfer('import time\ntime.sleep_ms(50)\ntime.sleep_ms(50)\nraise ValueError("test")\n')
        seen = set()
        while not transfer.done and sim.engine.snapshot().time_ns < 5_000_000_000:
            transfer.advance(sim)
            sim.run(sim.engine.snapshot().time_ns + 2_000_000, 10_000)
            transfer.consume(sim, sim.engine.events())
            seen.add(python_location(transfer, sim.engine, address))
        assert transfer.done
        assert {(2,'Live Python'), (3,'Live Python'), (4,'Traceback')} <= seen
    finally:
        sim.close()
