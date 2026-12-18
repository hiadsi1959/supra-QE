#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""Boucle Al FCC (ibrav=2, 1 atome) : les deux workflows sans lancement DFT."""
from __future__ import annotations

import json
import os
import shutil
import subprocess
import sys
from pathlib import Path

import pytest

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "api"))

import supra_epw_preflight as EPWPF  # noqa: E402


AL = {
    "material": "Al",
    "prefix": "Al",
    "outdir": "./",
    "pseudo_dir": "./pseudos/",
    "ibrav": 2,
    "nat": 1,
    "ntyp": 1,
    "ecutwfc": 40,
    "celldm1": 7.652,
    "species": [{"symbol": "Al", "mass": 26.9815, "pseudo": "Al.UPF"}],
    "positions": [{"sym": "Al", "x": 0, "y": 0, "z": 0}],
    "k_scf": [4, 4, 4],
    "k_nscf": [8, 8, 8],
    "k_nscf_epw": [4, 4, 4],
    "nq1": 2,
    "nq2": 2,
    "nq3": 2,
    "nbnd": 12,
}


def _node_generer():
    node = shutil.which("node")
    if not node:
        pytest.skip("node requis pour exécuter supra_inputs.js")
    script = r"""
const fs = require('fs');
const vm = require('vm');
const src = fs.readFileSync('interface/supra_inputs.js', 'utf8');
const ctx = { console };
vm.createContext(ctx);
vm.runInContext(src, ctx);
const p = JSON.parse(process.env.AL_JSON);
const all = ctx.SupraInputs.genererTousFichiers(p);
const classic = ctx.SupraInputs.genererFichiersWorkflow(p, 'classic');
const epw = ctx.SupraInputs.genererFichiersWorkflow(p, 'epw');
const pick = (bundle) => Object.fromEntries(
  Object.entries(bundle).map(([k, v]) => [k, v && v.content])
);
process.stdout.write(JSON.stringify({
  classic: pick(classic),
  epw: pick(epw),
  classicKeys: Object.keys(classic),
  epwKeys: Object.keys(epw),
  allClassicKeys: Object.keys(all.classic),
  allEpwKeys: Object.keys(all.epw),
}));
"""
    r = subprocess.run(
        [node, "-e", script],
        cwd=ROOT,
        capture_output=True,
        text=True,
        env={**os.environ, "AL_JSON": json.dumps(AL)},
    )
    assert r.returncode == 0, r.stderr or r.stdout
    return json.loads(r.stdout)


def test_al_both_workflows_generate_expected_files():
    data = _node_generer()
    assert "scf" in data["classic"] and "nscf" in data["classic"]
    assert "ph" in data["classic"] and "q2r" in data["classic"]
    assert "matdyn" in data["classic"]
    assert "epw" not in data["classic"]
    assert "scf" in data["epw"] and "ph" in data["epw"]
    assert "nscf" in data["epw"] and "epw" in data["epw"]
    assert "q2r" not in data["epw"] and "matdyn" not in data["epw"]


def test_al_fcc_stays_one_atom_ibrav2_in_both_workflows():
    data = _node_generer()
    for wf in ("classic", "epw"):
        scf = data[wf]["scf"]
        nscf = data[wf]["nscf"]
        ph = data[wf]["ph"]
        for blob in (scf, nscf):
            assert "ibrav = 2" in blob or "ibrav=2" in blob.replace(" ", "")
            assert "nat = 1" in blob or "nat=1" in blob.replace(" ", "")
            npos = blob.split("ATOMIC_POSITIONS", 1)[1]
            assert npos.count("  Al ") == 1
        assert "ldisp" in ph.lower() or "nq1" in ph


def test_al_classic_nscf_automatic_epw_nscf_crystal_no_nosym():
    data = _node_generer()
    classic_nscf = data["classic"]["nscf"]
    epw_nscf = data["epw"]["nscf"]
    assert "K_POINTS automatic" in classic_nscf
    assert "K_POINTS crystal" in epw_nscf
    assert "nosym" not in epw_nscf.lower()
    assert "K_POINTS crystal" not in classic_nscf
    n_k = int(epw_nscf.split("K_POINTS crystal", 1)[1].splitlines()[1].strip())
    assert n_k == 4 * 4 * 4


def test_al_epw_input_has_no_kmaps_and_omits_auto_windows():
    data = _node_generer()
    epw = data["epw"]["epw"]
    assert "kmaps" not in epw
    assert "dis_win_min" not in epw
    assert "elph" in epw.lower()
    assert "wannierize" in epw.lower() or "wannier" in epw.lower()


def test_al_cell_passes_preflight(tmp_path):
    err = EPWPF.ibrav_basis_error(2, [("Al", 0.0, 0.0, 0.0)])
    assert not err
    inp = tmp_path / "Al.scf.in"
    inp.write_text(
        "&CONTROL\n    prefix = 'Al'\n/\n"
        "&SYSTEM\n    ibrav = 2\n    nat = 1\n    ntyp = 1\n/\n"
        "ATOMIC_POSITIONS crystal\n  Al 0.0 0.0 0.0\n"
    )
    blocked = EPWPF.validate_cell_for_launch("pw.x", inp, tmp_path)
    assert blocked is None


def test_epw_chain_order_is_scf_ph_nscf_epw():
    text = (ROOT / "interface" / "supra_app.js").read_text(encoding="utf-8")
    start = text.index("const STEP_CHAIN")
    block = text[start : text.index("function absToApiRel", start)]
    epw = block.split("epw:", 1)[1]
    assert "ph:   { deps: ['scf']" in epw or 'ph:   { deps: ["scf"]' in epw
    assert "nscf: { deps: ['ph']" in epw or 'nscf: { deps: ["ph"]' in epw
    classic = block.split("classic:", 1)[1].split("epw:", 1)[0]
    assert "nscf:    { deps: ['scf']" in classic
    assert "ph:      { deps: ['nscf']" in classic
