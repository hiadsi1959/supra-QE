#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""Garde-fous EPW 6.1 : kmaps, grille NSCF crystal, fenêtres Wannier auto."""
from __future__ import annotations

import sys
from pathlib import Path

import pytest

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "api"))

import supra_epw_preflight as EPWPF  # noqa: E402


NSCF_SNIPPET = """
     number of k points=    4  Marzari-Vanderbilt smearing
     End of band structure calculation

          k = 0.0000 0.0000 0.0000 (   10 PWs)   bands (ev):

    10.0  20.0  30.0  36.0  40.0  50.0

     occupation numbers
     1.0000   1.0000   1.0000   1.0000   0.0000   0.0000

          k = 0.5000 0.0000 0.0000 (   10 PWs)   bands (ev):

    11.0  21.0  31.0  35.5  41.0  51.0

     occupation numbers
     1.0000   1.0000   1.0000   1.0000   0.0000   0.0000

     the Fermi energy is    35.0000 ev
"""


def test_strip_kmaps():
    t, changed = EPWPF.strip_kmaps("    elph = .true.\n    kmaps          = .false.\n    epbwrite = .true.\n")
    assert changed
    assert "kmaps" not in t
    t2, changed2 = EPWPF.strip_kmaps(t)
    assert not changed2


def test_kmesh_crystal_count():
    mesh = EPWPF.kmesh_crystal(2, 2, 2)
    assert mesh.startswith("K_POINTS crystal\n8\n")
    assert mesh.count("\n") >= 8


def test_suggest_windows_cover_ef_and_nbndsub():
    _nk, ef, eigs = EPWPF.parse_nscf_bands(NSCF_SNIPPET)
    assert ef == pytest.approx(35.0)
    assert len(eigs) == 2
    win = EPWPF.suggest_wannier_windows(eigs, ef, nbndsub=4)
    assert EPWPF.windows_valid(eigs, 4, win)
    assert win["dis_win_min"] < ef < win["dis_win_max"]
    assert win["dis_froz_min"] < ef < win["dis_froz_max"]


def test_bad_tutorial_windows_are_invalid():
    _nk, ef, eigs = EPWPF.parse_nscf_bands(NSCF_SNIPPET)
    bad = {
        "dis_win_min": -3.0,
        "dis_win_max": 15.0,
        "dis_froz_min": -3.0,
        "dis_froz_max": 8.0,
    }
    assert not EPWPF.windows_valid(eigs, 4, bad)


def test_prepare_epw_launch_strips_kmaps_and_sets_windows(tmp_path):
    inp = tmp_path / "Nb.epw.in"
    inp.write_text(
        "&inputepw\n"
        "    prefix = 'Nb'\n"
        "    kmaps = .false.\n"
        "    nbndsub = 4\n"
        "    nk1 = 2, nk2 = 2, nk3 = 2\n"
        "    dis_win_min = -3.0\n"
        "    dis_win_max = 15.0\n"
        "    dis_froz_min = -3.0\n"
        "    dis_froz_max = 8.0\n"
        "/\n",
        encoding="utf-8",
    )
    nscf = tmp_path / "Nb.nscf.out"
    nscf.write_text(
        NSCF_SNIPPET.replace("number of k points=    4", "number of k points=    8"),
        encoding="utf-8",
    )
    err, notes = EPWPF.prepare_epw_launch(inp, tmp_path)
    assert err is None
    text = inp.read_text(encoding="utf-8")
    assert "kmaps" not in text
    assert any("kmaps" in n for n in notes)
    assert "dis_win_min    = -3" not in text
    assert any("Fenêtres Wannier auto" in n for n in notes)


def test_prepare_epw_launch_refuses_ibz_mismatch(tmp_path):
    inp = tmp_path / "Nb.epw.in"
    inp.write_text(
        "&inputepw\n    prefix = 'Nb'\n    nbndsub = 4\n    nk1 = 8, nk2 = 8, nk3 = 8\n/\n",
        encoding="utf-8",
    )
    (tmp_path / "Nb.nscf.out").write_text(
        "     number of k points=    65  Marzari-Vanderbilt\n"
        "     the Fermi energy is    35.0 ev\n",
        encoding="utf-8",
    )
    err, _notes = EPWPF.prepare_epw_launch(inp, tmp_path)
    assert err is not None
    assert "65" in err and "512" in err


def test_ibrav3_two_atoms_is_rejected():
    err = EPWPF.ibrav_basis_error(
        3,
        [("Nb", 0.0, 0.0, 0.0), ("Nb", 0.5, 0.5, 0.5)],
    )
    assert err and "ibrav=3" in err
    assert EPWPF.ibrav_basis_error(3, [("Nb", 0.0, 0.0, 0.0)]) is None
    assert EPWPF.ibrav_basis_error(
        1,
        [("Nb", 0.0, 0.0, 0.0), ("Nb", 0.5, 0.5, 0.5)],
    ) is None


def test_validate_cell_refuses_ph_on_bcc_supercell(tmp_path):
    scf = tmp_path / "Nb.scf.in"
    scf.write_text(
        "&SYSTEM\n    ibrav = 3\n    nat = 2\n/\n"
        "ATOMIC_POSITIONS crystal\n"
        "  Nb 0.0 0.0 0.0\n"
        "  Nb 0.5 0.5 0.5\n",
        encoding="utf-8",
    )
    ph = tmp_path / "Nb.ph.in"
    ph.write_text("&INPUTPH\n    prefix = 'Nb'\n/\n", encoding="utf-8")
    err = EPWPF.validate_cell_for_launch("ph.x", ph, tmp_path)
    assert err and "ibrav=3" in err


def test_prepare_nscf_launch_rewrites_automatic(tmp_path):
    epw_dir = tmp_path / "epw"
    epw_dir.mkdir()
    nscf = epw_dir / "Nb.nscf.in"
    nscf.write_text(
        "&CONTROL\n    calculation = 'nscf'\n/\n"
        "&SYSTEM\n    ibrav = 3\n    nat = 1\n    ntyp = 1\n    ecutwfc = 60\n    nbnd = 30\n/\n"
        "K_POINTS automatic\n  8 8 8  0 0 0\n",
        encoding="utf-8",
    )
    notes = EPWPF.prepare_nscf_launch(nscf)
    text = nscf.read_text(encoding="utf-8")
    assert notes
    assert "K_POINTS crystal" in text
    assert "K_POINTS automatic" not in text
    assert "nosym = .true." in text
    assert "\n512\n" in text
