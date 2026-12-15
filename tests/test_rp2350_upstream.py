"""Pinned unmodified Raspberry Pi sources with upstream GPIO/math settings."""
import hashlib
import json
from pathlib import Path
import struct

import pytest

from rp2040_sim.engine import Engine, Stop
from rp2040_sim.sdk_projects import ProjectBuilder, SdkProjectSpec
from rp2040_sim.sdk_tools import ToolchainProfile
from test_rp2350_sdk import sdk, run_to

ROOT = Path(__file__).resolve().parents[1]
SOURCES = ROOT/'firmware/rp2350_phase3/upstream'


def test_upstream_sources_match_the_pinned_distribution():
    provenance = json.loads((SOURCES/'provenance.json').read_text())
    assert provenance['commit'] == '4c3a3dc0196dd426fddd709616d0da984e027bab'
    for name, expected in provenance['files'].items():
        assert hashlib.sha256((SOURCES/name).read_bytes()).hexdigest() == expected


@pytest.fixture(scope='module')
def images(sdk, tmp_path_factory):
    root = tmp_path_factory.mktemp('upstream-pico2')
    profile = ToolchainProfile.discover(sdk_path=str(sdk), board='pico2')
    images = {}
    for target in ('blink', 'hello_serial', 'hello_dcp'):
        result = ProjectBuilder(SdkProjectSpec(str(SOURCES), target), profile, target='pico2', cache_root=root).build()
        assert result.manifest.verified, result.manifest.reasons
        for command in result.target.compile_commands:
            args = command['arguments']
            assert not any(a.startswith(('-DPICO_USE_GPIO_COPROCESSOR=', '-DPICO_EMBED_XIP_SETUP=', '-DPICO_USE_STACK_GUARDS=')) for a in args)
        images[target] = result.path
    return images


def test_upstream_blink_and_hello_serial(images):
    for target, deadline in (('blink',1_100_000_000),('hello_serial',2_100_000_000)):
        with Engine(board='pico2') as engine:
            engine.load(images[target], startup='sdk')
            first = run_to(engine,deadline)
            if target == 'blink':
                assert [e.value for e in first if e.kind == 1 and e.source == 25] == [1,0,1,0,1]
            else:
                assert bytes(e.value for e in first if e.kind == 2) == b'Hello, world!\r\n'*3
            engine.reset()
            assert run_to(engine,deadline,budget=4096) == first


def test_upstream_dcp_dot_filter_and_fft(images):
    with Engine(board='pico2') as engine:
        engine.load(images['hello_dcp'], startup='sdk')
        events = run_to(engine,200_000_000,stop=Stop.BREAKPOINT)
        output = bytes(e.value for e in events if e.kind == 2).decode().replace('\r','')
        assert '(1,2,3).(4,5,6)=32\n' in output
        assert '=28.999999999999091\n' in output
        assert 'Radix-2 butterfly of (2+3j,5+7j)=(7+10j,-3-4j)\n' in output
        assert '=(7+10j,5.5-13.5j)\n' in output
        assert '=(-8+26j,12-20j)\n' in output
        # The upstream radix-4 routine emits bins in bit-reversed order.
        assert '=(59+70j,-33-30j,-45+22j,27-50j)\n' in output
        # Independent direct-form filter recurrence, rounded once per sample.
        def f32(value): return struct.unpack('<f',struct.pack('<f',value))[0]
        b0,b1,b2,a1,a2 = map(f32,(.3070432,.6140864,.3070432,.06406406,.3139685))
        x1=x2=y1=y2=0.
        expected=[]
        for n in range(20):
            x=1. if n==0 else 0.
            y=f32(b0*x+b1*x1+b2*x2-a1*y1-a2*y2)
            expected.append(y)
            x2,x1,y2,y1=x1,x,y1,y
        actual=[float(line.split('=')[1]) for line in output.splitlines() if line.startswith('y[')]
        assert actual == pytest.approx(expected,rel=5e-6,abs=1e-12)
