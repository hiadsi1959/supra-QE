#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""
Tests endpoints & logique métier — supra-QE (P2 — industrialisation).

Couvre (en plus de test_api_smoke.py et test_api_security.py) :
  * Logique métier pure : parse_matdyn_lambda, parse_epw_output,
    tc_mcmillan, tc_allen_dynes, detect_pseudo_kind, _extract_final_structure.
  * Endpoints : /api/results/{tc,epw,alpha2F,compare}, /api/file/read,
    /api/job/<id>, /api/materials/search, /api/relaxed/{list,upload},
    /api/pseudo/{list,upload}.

Exécuter :
    .venv/bin/pytest tests/test_api_endpoints.py -v
"""
from __future__ import annotations

import json
import math
import os
import sys
from pathlib import Path

import pytest

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "api"))

import supra_api  # noqa: E402
import supra_results  # noqa: E402


# ════════════════════════════  SECTION 1 : FIXTURES  ════════════════════════════


@pytest.fixture
def client():
    supra_api.app.config["TESTING"] = True
    with supra_api.app.test_client() as c:
        yield c


@pytest.fixture(autouse=True)
def _isolated_paths(monkeypatch, tmp_path):
    """Redirige les chemins globaux vers tmp_path pour isoler chaque test."""
    inp = tmp_path / "inputs"
    out = tmp_path / "outputs"
    pse = tmp_path / "pseudos"
    tmp = tmp_path / "tmp"
    logs = tmp_path / "logs"
    for d in (inp, out, pse, tmp, logs):
        d.mkdir(parents=True, exist_ok=True)
    monkeypatch.setattr(supra_api, "INPUTS_DIR", inp)
    monkeypatch.setattr(supra_api, "OUTPUTS_DIR", out)
    monkeypatch.setattr(supra_api, "PSEUDOS_DIR", pse)
    monkeypatch.setattr(supra_api, "TMP_DIR", tmp)
    monkeypatch.setattr(supra_api, "LOGS_DIR", logs)
    monkeypatch.setattr(supra_api, "REPO_ROOT", tmp_path)
    yield {"inputs": inp, "outputs": out, "pseudos": pse, "tmp": tmp, "logs": logs}


@pytest.fixture(autouse=True)
def _clean_jobs():
    """Vide le dict JOBS entre tests (évite la pollution d'état)."""
    supra_api.JOBS.clear()
    yield
    supra_api.JOBS.clear()


# Petites fixtures string : outputs QE synthétiques contenant les marqueurs regex

FAKE_MATDYN_OUT = """\
     Program MATDYN v.7.0     starts ...
     electron-phonon coupling

         lambda :   0.85
       <log w>  =   412.3 K
         mu*    :   0.10
     Tc               =    19.4 K

     END
"""

FAKE_EPW_OUT = """\
     Program EPW v.5.8 starts ...

     Electron-phonon coupling strength    =   1.20
      omega_log =  220.5 K
      laniso = .true.
      muc = 0.10

      Solving anisotropic Eliashberg equations...

      Temperature   1.000 K   max Delta = 4.123 meV
      Temperature   5.000 K   max Delta = 3.987 meV
      Temperature  10.000 K   max Delta = 3.012 meV
      Temperature  15.000 K   max Delta = 1.456 meV
      Temperature  19.500 K   max Delta = 0.345 meV
      Temperature  20.000 K   max Delta = 0.000 meV

     END
"""

FAKE_VCRELAX_OUT = """\
     Program PWSCF v.7.0 starts ...

     bravais-lattice index     =    3
     kinetic-energy cutoff     =   60.00 Ry
     charge density cutoff     =  240.00 Ry

     CELL_PARAMETERS (alat=  6.5000)
      1.000000000  0.000000000  0.000000000
      0.000000000  1.000000000  0.000000000
      0.000000000  0.000000000  1.000000000

     ATOMIC_POSITIONS (crystal)
     Nb    0.000000000  0.000000000  0.000000000
     Nb    0.500000000  0.500000000  0.500000000

     ATOMIC_SPECIES
     Nb   92.906   Nb.upf

     Begin final coordinates
     CELL_PARAMETERS (alat=  6.5000)
      0.987654321  0.000000000  0.000000000
      0.000000000  0.987654321  0.000000000
      0.000000000  0.000000000  0.987654321

     ATOMIC_POSITIONS (crystal)
     Nb    0.000000000  0.000000000  0.000000000
     Nb    0.500000000  0.500000000  0.500000000

     END
     JOB DONE
"""

FAKE_UPF_NC = """\
<UPF version="2.0.1">
  <PP_INFO>
    Test Norm-Conserving UPF for supra-QE testsuite
  </PP_INFO>
  <PP_HEADER
    generated="Test"
    Element="Nb"
    pseudo_type="NC">
  </PP_HEADER>
</UPF>
"""

FAKE_UPF_USPP = """\
<UPF version="2.0.1">
  <PP_INFO>
    Test USPP UPF for supra-QE testsuite (incompatible with ph.x)
  </PP_INFO>
  <PP_HEADER
    generated="Test"
    Element="Nb"
    pseudo_type="US"
    is_ultrasoft="T">
  </PP_HEADER>
</UPF>
"""

FAKE_UPF_PAW = """\
<UPF version="2.0.1">
  <PP_INFO>
    Test PAW UPF for supra-QE testsuite (incompatible with ph.x)
  </PP_INFO>
  <PP_HEADER
    generated="Test"
    Element="Nb"
    pseudo_type="PAW"
    is_paw="T">
  </PP_HEADER>
  <PP_PAW>
    test
  </PP_PAW>
</UPF>
"""

FAKE_A2F_DAT = """\
# a2F.dat : classique Supra-QE (synthetic test data)
# omega(meV)   alpha2F(omega)   lambda(omega)
   0.0    0.0000    0.0000
   5.0    0.0150    0.0200
  10.0    0.0820    0.1100
  15.0    0.0510    0.1800
  20.0    0.0240    0.2150
  25.0    0.0120    0.2400
"""


def _post(client, route: str, payload: dict):
    return client.post(route, data=json.dumps(payload),
                       content_type="application/json")


# ════════════════════════  SECTION 2 : UNIT-TESTS MÉTIER  ════════════════════════


def test_parse_matdyn_lambda_extracts_known_fields():
    """parse_matdyn_lambda doit retourner λ, ω_log (K et cm⁻¹), μ*, Tc McMillan."""
    parsed = supra_api.parse_matdyn_lambda(FAKE_MATDYN_OUT)
    assert parsed["lambda"] == pytest.approx(0.85)
    assert parsed["omega_log_K"] == pytest.approx(412.3)
    assert parsed["mu_star"] == pytest.approx(0.10)
    assert parsed["tc_mcmillan"] == pytest.approx(19.4)


def test_parse_matdyn_lambda_returns_none_for_empty():
    """Un texte vide ne doit lever aucune exception et retourner None partout."""
    parsed = supra_api.parse_matdyn_lambda("")
    assert parsed["lambda"] is None
    assert parsed["omega_log_K"] is None
    assert parsed["tc_mcmillan"] is None


def test_tc_mcmillan_known_value_reproduces_formula():
    """Vérifie la formule McMillan (1968) sur des valeurs de référence."""
    # λ = 0.85, ω_log = 412.3 K, μ* = 0.10 → Tc connu ~ 19.4 K (sortie QE)
    tc = supra_api.tc_mcmillan(0.85, 412.3, 0.10)
    assert tc is not None
    # Recalcul à la main
    expo = -1.04 * (1.0 + 0.85) / (0.85 - 0.10 * (1.0 + 0.62 * 0.85))
    tc_ref = (412.3 / 1.20) * math.exp(expo)
    assert tc == pytest.approx(tc_ref, rel=1e-9)


def test_tc_formulas_frozen_reference_point():
    """Point figé McMillan + Allen–Dynes (λ=1, ω_log=200 K, μ*=0.10, ω₂=250 K).

    Les décimales sont l'arithmétique des formules de McMillan (1968) et
    Allen–Dynes (1975), pas une Tc expérimentale.
    """
    tc_mc = supra_api.tc_mcmillan(1.0, 200.0, 0.10)
    tc_ad = supra_api.tc_allen_dynes(1.0, 200.0, 0.10, omega_2_K=250.0)
    assert tc_mc == pytest.approx(13.927921566425802, rel=1e-12)
    assert tc_ad == pytest.approx(14.88179485694403, rel=1e-12)
    assert tc_ad > tc_mc


def test_parse_lambda_accepts_cm_caret_minus_one():
    """« cm^-1 » ne doit pas être lu comme des kelvins."""
    parsed = supra_results.parse_lambda_out("lambda = 0.82   omega_log = 180.0 cm^-1\n")
    assert parsed["lambda"] == pytest.approx(0.82)
    assert parsed["omega_log_K"] == pytest.approx(180.0 * supra_results.K_PER_CM1, rel=1e-12)


def test_epw_mpi_extra_args_sets_npool():
    """EPW 6.1 exige nproc = npool × nimage : mpirun -np N → -npool N."""
    assert supra_api._qe_mpi_extra_args('epw.x', 2) == ['-npool', '2']
    assert supra_api._qe_mpi_extra_args('epw.x', 1) == ['-npool', '1']
    assert supra_api._qe_mpi_extra_args('ph.x', 4) == []
    assert supra_api._qe_mpi_extra_args('pw.x', 4) == []


def test_tc_mcmillan_returns_none_for_invalid_regime():
    """Cas pathologique : λ ≤ μ* → pas de solution physique."""
    assert supra_api.tc_mcmillan(0.05, 200.0, 0.10) is None
    assert supra_api.tc_mcmillan(0.10, 200.0, 0.10) is None


def test_tc_allen_dynes_equals_mcmillan_when_omega2_missing():
    """Sans ω₂, Allen-Dynes doit retomber sur McMillan×f1 (f2=1)."""
    tc_mc = supra_api.tc_mcmillan(1.2, 200.0, 0.10)
    tc_ad = supra_api.tc_allen_dynes(1.2, 200.0, 0.10)
    assert tc_mc is not None and tc_ad is not None
    # f1 > 1 quand λ grand → tc_ad doit être > tc_mc
    assert tc_ad > tc_mc


def test_tc_allen_dynes_uses_omega2_correction():
    """Avec ω₂, le facteur f2 doit corriger à la hausse ou à la baisse."""
    tc_no_omega2 = supra_api.tc_allen_dynes(1.2, 200.0, 0.10)
    # ω₂ >> ω_log → f2 > 1 → Tc plus élevé
    tc_with_omega2 = supra_api.tc_allen_dynes(1.2, 200.0, 0.10, omega_2_K=400.0)
    assert tc_with_omega2 > tc_no_omega2


def test_parse_epw_output_extracts_tc_and_temp_gap_table():
    """Sortie EPW standard : λ, ω_log, tableau (T, Δ) → Tc + gap(0)."""
    parsed = supra_api.parse_epw_output(FAKE_EPW_OUT)
    assert parsed["lambda"]        == pytest.approx(1.20)
    assert parsed["omega_log_K"]   == pytest.approx(220.5)
    assert parsed["tc_K"]          == pytest.approx(19.5)
    assert parsed["gap_meV"]       == pytest.approx(4.123)
    assert parsed["is_anisotropic"] is True
    assert parsed["mu_c"]          == pytest.approx(0.10)
    assert len(parsed["temp_gap"]) == 6


def test_parse_epw_output_returns_defaults_for_empty_text():
    """Sortie vide → tous les champs à None / temp_gap vide (robustesse)."""
    parsed = supra_api.parse_epw_output("")
    assert parsed["lambda"]         is None
    assert parsed["omega_log_K"]    is None
    assert parsed["omega_log_meV"]  is None
    assert parsed["tc_K"]           is None
    assert parsed["gap_meV"]        is None
    assert parsed["mu_c"]           is None
    assert parsed["temp_gap"]       == []
    assert parsed["is_anisotropic"] is None


def test_detect_pseudo_kind_distinguishes_nc_paw_uspp_from_text(tmp_path):
    """Doit classifier correctement les 3 familles NC / USPP / PAW."""
    f_nc = tmp_path / "Nb_NC.upf"
    f_paw = tmp_path / "Nb_PAW.upf"
    f_uspp = tmp_path / "Nb_USPP.upf"
    f_nc.write_text(FAKE_UPF_NC)
    f_paw.write_text(FAKE_UPF_PAW)
    f_uspp.write_text(FAKE_UPF_USPP)
    assert supra_api.detect_pseudo_kind(f_nc) == "NC"
    assert supra_api.detect_pseudo_kind(f_paw) == "PAW"
    assert supra_api.detect_pseudo_kind(f_uspp) == "USPP"


def test_detect_pseudo_kind_oncv_is_ultrasoft_F_reste_nc(tmp_path):
    """Régression : is_ultrasoft=\"F\" ne doit PAS être classé USPP (ONCV PseudoDojo)."""
    f = tmp_path / "Nb_ONCV_PBE-1.2.upf"
    f.write_text("""\
<UPF version="2.0.1">
  <PP_INFO>
    ONCVPSP (Optimized Norm-Conserving Vanderbilt Pseudopotential)
  </PP_INFO>
  <PP_HEADER
    generated="Generated using ONCVPSP code by D. R. Hamann"
    Element="Nb"
    pseudo_type="NC"
    is_ultrasoft="F"
    is_paw="F">
  </PP_HEADER>
</UPF>
""")
    assert supra_api.detect_pseudo_kind(f) == "NC"


def test_detect_pseudo_kind_accepte_nom_court_nc(tmp_path):
    """Nb.upf sans ONCV dans le nom → toujours NC si l'en-tête l'est."""
    f = tmp_path / "Nb.upf"
    f.write_text(FAKE_UPF_NC)
    assert supra_api.detect_pseudo_kind(f) == "NC"


def test_pseudo_check_resout_nc_meme_element_nom_different(client, _isolated_paths):
    """Demande Nb.upf absent → accepte Nb_ONCV_PBE-1.2.upf présent (NC)."""
    pdir = _isolated_paths["pseudos"]
    (pdir / "Nb_ONCV_PBE-1.2.upf").write_text("""\
<UPF version="2.0.1">
  <PP_HEADER Element="Nb" pseudo_type="NC" is_ultrasoft="F" is_paw="F">
  </PP_HEADER>
</UPF>
""")
    resp = _post(client, "/api/pseudo/check",
                 {"pseudos": ["Nb.upf"], "pseudo_dir": str(pdir)})
    assert resp.status_code == 200
    data = resp.get_json()
    assert data["all_nc"] is True
    assert data["results"][0]["kind"] == "NC"
    assert data["results"][0]["name"] == "Nb_ONCV_PBE-1.2.upf"
    assert data["results"][0]["resolved_from"] == "Nb.upf"


def test_detect_pseudo_kind_returns_missing_for_absent(tmp_path):
    assert supra_api.detect_pseudo_kind(tmp_path / "does_not_exist.upf") == "MISSING"


def test_extract_final_structure_parses_cell_positions_species():
    """Doit extraire correctement CELL_PARAMETERS + ATOMIC_POSITIONS + ATOMIC_SPECIES."""
    struct = supra_api._extract_final_structure(FAKE_VCRELAX_OUT)
    assert struct is not None
    assert struct["nat"] == 2
    assert struct["ntyp"] == 1
    assert struct["cell_unit"] == "alat"
    assert struct["alat"] == pytest.approx(6.50)
    # Structure finale (dernier bloc Begin final coordinates) :
    # les vecteurs de maille sont diagonalisés à 0.98765 (relaxation)
    assert struct["cell_parameters"][0][0] == pytest.approx(0.987654321)
    assert struct["cell_parameters"][1][1] == pytest.approx(0.987654321)
    assert struct["cell_parameters"][2][2] == pytest.approx(0.987654321)
    # ATOMIC_POSITIONS crystal — la fixture utilise 2x "Nb" (symbole pur
    # sans indexation "Nb1") car la regex API impose [A-Za-z]{1,3} lettres
    assert struct["positions_unit"] == "crystal"
    assert len(struct["positions"]) == 2
    assert struct["positions"][0]["sym"] == "Nb"
    assert struct["positions"][1]["sym"] == "Nb"
    # ATOMIC_SPECIES
    assert struct["species"][0]["symbol"] == "Nb"
    assert struct["species"][0]["mass"] == pytest.approx(92.906)
    # Paramètres pwscf remontés
    assert struct["ecutwfc"] == pytest.approx(60.0)


def test_extract_final_structure_returns_none_for_garbage():
    """Si le texte n'a aucun motif reconnu, _extract_final_structure → None."""
    assert supra_api._extract_final_structure("") is None
    assert supra_api._extract_final_structure("lorem ipsum dolor sit amet") is None


# ════════════════════════════  SECTION 3 : ENDPOINTS /api/results/*  ═══════════


def test_api_results_tc_returns_parsed_lambda_omega_and_formulas(client, _isolated_paths):
    """Endpoint /api/results/tc doit appeler parse_matdyn_lambda + tc_mcmillan + allen_dynes."""
    import math as _math
    matd = _isolated_paths["outputs"] / "Nb" / "Nb.matdyn.out"
    matd.parent.mkdir(parents=True, exist_ok=True)
    matd.write_text(FAKE_MATDYN_OUT)

    # REPO_ROOT est monkeypatché sur tmp_path → chemin relatif suffit
    resp = _post(client, "/api/results/tc",
                 {"matdyn_out": "outputs/Nb/Nb.matdyn.out"})
    assert resp.status_code == 200
    data = resp.get_json()
    assert data["ok"] is True
    assert data["parsed"]["lambda"] == pytest.approx(0.85)
    assert data["parsed"]["tc_mcmillan"] == pytest.approx(19.4)
    # Recalculé via les formules pures : doit concorder avec mu_star_used = 0.10
    expo = -1.04 * (1.0 + 0.85) / (0.85 - 0.10 * (1.0 + 0.62 * 0.85))
    tc_ref = (412.3 / 1.20) * _math.exp(expo)
    assert data["tc_mcmillan_K"] == pytest.approx(tc_ref, rel=1e-9)
    assert data["tc_allen_dynes_K"] >= data["tc_mcmillan_K"]


def test_api_results_tc_returns_404_for_missing_file(client):
    resp = _post(client, "/api/results/tc", {"matdyn_out": "outputs/nope/Nb.matdyn.out"})
    assert resp.status_code == 404
    assert resp.get_json()["ok"] is False


def test_api_results_epw_extracts_tc_and_temperature_table(client, _isolated_paths):
    epw = _isolated_paths["outputs"] / "Nb" / "Nb.epw.out"
    epw.parent.mkdir(parents=True, exist_ok=True)
    epw.write_text(FAKE_EPW_OUT)

    resp = _post(client, "/api/results/epw", {"epw_out": "outputs/Nb/Nb.epw.out"})
    assert resp.status_code == 200
    data = resp.get_json()
    assert data["ok"] is True
    assert data["parsed"]["tc_K"] == pytest.approx(19.5)
    assert data["parsed"]["gap_meV"] == pytest.approx(4.123)
    # 6 lignes (T, Δ) du tableau temp_gap
    assert len(data["parsed"]["temp_gap"]) == 6


def test_api_results_epw_falls_back_to_default_mustar(client, _isolated_paths):
    """Si muc absent du fichier → fallback μ* fourni par l'appelant."""
    epw = _isolated_paths["outputs"] / "Nb" / "Nb.epw.out"
    epw.parent.mkdir(parents=True, exist_ok=True)
    epw.write_text(FAKE_EPW_OUT.replace("muc = 0.10", ""))

    resp = _post(client, "/api/results/epw",
                 {"epw_out": "outputs/Nb/Nb.epw.out", "mu_star": 0.13})
    assert resp.status_code == 200
    assert resp.get_json()["parsed"]["mu_c"] == pytest.approx(0.13)


def test_api_results_alpha2f_parses_three_columns(client, _isolated_paths):
    a2f = _isolated_paths["outputs"] / "Nb" / "classic" / "a2F.dat"
    a2f.parent.mkdir(parents=True, exist_ok=True)
    a2f.write_text(FAKE_A2F_DAT)

    resp = _post(client, "/api/results/alpha2F",
                 {"a2f_file": "outputs/Nb/classic/a2F.dat"})
    assert resp.status_code == 200
    data = resp.get_json()
    assert data["ok"] is True
    assert data["n_points"] == 6
    assert data["omega"][0] == pytest.approx(0.0)
    assert data["omega"][-1] == pytest.approx(25.0)
    # a2F croît puis décroît (lambda cumulatif monotone)
    assert data["lambda_w"][-1] >= data["lambda_w"][0]


def test_api_results_compare_finds_classic_and_epw_files(client, _isolated_paths):
    """Doit charger les α²F classic + epw en cherchant dans plusieurs chemins possibles."""
    material = "Nb"
    # a2F classique
    cls = _isolated_paths["outputs"] / material / "classic" / "a2F.dat"
    cls.parent.mkdir(parents=True, exist_ok=True)
    cls.write_text(FAKE_A2F_DAT)
    # a2F EPW
    epw = _isolated_paths["outputs"] / material / "epw" / f"{material}.a2f"
    epw.parent.mkdir(parents=True, exist_ok=True)
    epw.write_text(FAKE_A2F_DAT.replace("alpha2F", "alpha2F_epw"))

    resp = _post(client, "/api/results/compare", {"material": material})
    assert resp.status_code == 200
    data = resp.get_json()
    assert data["ok"] is True
    assert data["classic"] is not None
    assert data["epw"] is not None
    assert data["classic"]["n_points"] == 6


# ════════════════════════════  SECTION 4 : I/O — files, jobs, materials, relaxed, pseudo  ═════════


def test_api_file_read_returns_content_for_existing_file(client, _isolated_paths):
    f = _isolated_paths["inputs"] / "test_read.txt"
    f.parent.mkdir(parents=True, exist_ok=True)
    f.write_text("hello world\n")

    resp = _post(client, "/api/file/read", {"path": "inputs/test_read.txt"})
    assert resp.status_code == 200
    assert resp.get_json()["content"] == "hello world\n"


def test_api_scf_classify_isolant_should_stop(client, _isolated_paths):
    out = _isolated_paths["outputs"] / "Si" / "classic"
    out.mkdir(parents=True, exist_ok=True)
    (out / "Si.scf.out").write_text(
        "     highest occupied, lowest unoccupied level (ev):     5.20    7.90\n"
        "     Band Gap                        =     2.70 eV\n"
        "     the system is insulating\n"
        "     JOB DONE\n",
        encoding="utf-8",
    )
    resp = _post(client, "/api/scf/classify", {"path": "outputs/Si/classic/Si.scf.out"})
    assert resp.status_code == 200
    body = resp.get_json()
    assert body["ok"] is True
    assert body["character"] == "insulator"
    assert body["should_stop"] is True
    assert body["gap_eV"] == pytest.approx(2.70)


def test_api_scf_classify_metal_continue(client, _isolated_paths):
    out = _isolated_paths["outputs"] / "Nb" / "classic"
    out.mkdir(parents=True, exist_ok=True)
    (out / "Nb.scf.out").write_text(
        "          k = 0.0000 0.0000 0.0000 ( 100 PWs)   bands (ev):\n"
        "    10.0000  12.0000  12.0500  15.0000\n"
        "     occupation numbers\n"
        "     1.0000   0.5100   0.0000   0.0000\n"
        "     the Fermi energy is    12.0200 ev\n"
        "     JOB DONE\n",
        encoding="utf-8",
    )
    resp = _post(client, "/api/scf/classify", {"path": "outputs/Nb/classic/Nb.scf.out"})
    assert resp.status_code == 200
    body = resp.get_json()
    assert body["character"] == "metal"
    assert body["should_stop"] is False


def test_api_scf_classify_missing_file(client):
    resp = _post(client, "/api/scf/classify", {"path": "outputs/missing/classic/x.scf.out"})
    assert resp.status_code == 404
    assert resp.get_json()["ok"] is False


def test_api_file_read_returns_404_for_missing_file(client):
    resp = _post(client, "/api/file/read", {"path": "inputs/does-not-exist.txt"})
    assert resp.status_code == 404
    assert resp.get_json()["ok"] is False


def test_api_file_read_blocked_for_path_traversal(client):
    """_safe_path refuse hors racines de lecture (inputs/…) → 404."""
    resp = _post(client, "/api/file/read", {"path": "../../../etc/passwd"})
    assert resp.status_code == 404


def test_api_file_read_blocked_for_config_env(client):
    """config.env ne doit jamais être lisible via l'API."""
    resp = _post(client, "/api/file/read", {"path": "config.env"})
    assert resp.status_code == 404
    assert resp.get_json().get("ok") is False


def test_api_file_read_blocked_for_api_sources(client):
    """Les sources de l'API ne sont pas dans les racines de lecture."""
    resp = _post(client, "/api/file/read", {"path": "api/supra_api.py"})
    assert resp.status_code == 404


def test_api_file_stat_reports_job_done_for_finished_output(client, _isolated_paths):
    """L'interface s'appuie sur job_done pour autoriser l'étape suivante."""
    out = _isolated_paths["outputs"] / "Nb" / "classic" / "Nb.scf.out"
    out.parent.mkdir(parents=True, exist_ok=True)
    out.write_text("     convergence has been achieved\n\n   JOB DONE.\n")

    resp = _post(client, "/api/file/stat",
                 {"paths": ["outputs/Nb/classic/Nb.scf.out"]})
    assert resp.status_code == 200
    info = resp.get_json()["results"]["outputs/Nb/classic/Nb.scf.out"]
    assert info["exists"] is True
    assert info["job_done"] is True
    assert info["has_error"] is False


def test_api_file_stat_flags_eliashberg_gap_not_hang(client, _isolated_paths):
    """Al smoke : λ écrit puis estimate_tc_gap — erreur QE, pas une interruption."""
    out = _isolated_paths["outputs"] / "Al" / "epw" / "Al.epw.out"
    out.parent.mkdir(parents=True, exist_ok=True)
    out.write_text(
        "     Program EPW v.6.1 starts on 18Dec2026 at 21:03:38\n"
        "     Electron-phonon coupling strength =    0.1005705\n"
        " %%%%%%%%%%%%%%%%%%%%%%%%%%%%%%%%%%%%%%%%%%%%%%%%%%%%%%%%%%%%%%%%%%%%%%%%%%%%%%\n"
        "     Error in routine estimate_tc_gap (1):\n"
        "     initial guess for gap edge should be > 0.d0\n"
        " %%%%%%%%%%%%%%%%%%%%%%%%%%%%%%%%%%%%%%%%%%%%%%%%%%%%%%%%%%%%%%%%%%%%%%%%%%%%%%\n"
        "     stopping ...\n"
        "Abort(1) on node 0 (rank 0 in comm 0): application called MPI_Abort\n",
        encoding="utf-8",
    )
    resp = _post(client, "/api/file/stat", {"path": "outputs/Al/epw/Al.epw.out"})
    info = resp.get_json()["results"]["outputs/Al/epw/Al.epw.out"]
    assert info["job_done"] is False
    assert info["has_error"] is True
    assert info.get("error_kind") == "eliashberg_gap"


def test_api_file_stat_flags_qe_error_output(client, _isolated_paths):
    out = _isolated_paths["outputs"] / "Nb" / "classic" / "Nb.nscf.out"
    out.parent.mkdir(parents=True, exist_ok=True)
    out.write_text("%%%%%%%%%%%%%%%%\n Error in routine c_bands (1):\n too many bands\n")

    resp = _post(client, "/api/file/stat", {"path": "outputs/Nb/classic/Nb.nscf.out"})
    info = resp.get_json()["results"]["outputs/Nb/classic/Nb.nscf.out"]
    assert info["job_done"] is False
    assert info["has_error"] is True
    assert info.get("error_kind") == "qe_error"


def test_api_file_stat_reports_missing_and_directories(client, _isolated_paths):
    save = _isolated_paths["inputs"] / "Nb" / "epw" / "save"
    save.mkdir(parents=True, exist_ok=True)

    resp = _post(client, "/api/file/stat",
                 {"paths": ["inputs/Nb/epw/save", "inputs/Nb/epw/absent.out",
                            "../../../etc/passwd"]})
    res = resp.get_json()["results"]
    assert res["inputs/Nb/epw/save"]["exists"] is True
    assert res["inputs/Nb/epw/save"]["is_dir"] is True
    assert res["inputs/Nb/epw/absent.out"]["exists"] is False
    assert res["../../../etc/passwd"]["exists"] is False


def test_api_job_returns_404_for_unknown_id(client):
    resp = client.get("/api/job/sqe_999_doesnotexist")
    assert resp.status_code == 404
    assert resp.get_json()["ok"] is False


def test_api_job_returns_known_job_state(client):
    """Insère un job dans JOBS et vérifie l'exposition via /api/job/<id>."""
    supra_api.JOBS["job_test_001"] = {
        "program": "pw.x", "input": "x.in", "output": "x.out",
        "status": "completed", "progress": 100, "message": "OK",
        "start": 0.0, "elapsed": "1.0s", "returncode": 0,
        "proc": object(),  # ne doit pas fuiter dans le JSON
    }
    resp = client.get("/api/job/job_test_001")
    assert resp.status_code == 200
    data = resp.get_json()
    assert data["ok"] is True
    assert data["status"] == "completed"
    assert data["program"] == "pw.x"
    assert "proc" not in data
    assert "start" not in data


@pytest.mark.parametrize("query,expected_found,must_contain", [
    ("ExistingMat", True, "ExistingMat"),       # exact match (lowercased)
    ("existingmat", True, "ExistingMat"),       # case-insensitive
    ("inexistant",  False, None),
])
def test_api_materials_search(client, _isolated_paths, query, expected_found, must_contain):
    """Recherche par nom (insensible à la casse, partiel en fallback)."""
    dir_ = _isolated_paths["inputs"] / "ExistingMat"
    dir_.mkdir(parents=True, exist_ok=True)
    (dir_ / "config.json").write_text("{}")

    resp = _post(client, "/api/materials/search", {"material": query})
    assert resp.status_code == 200
    data = resp.get_json()
    assert data["found"] is expected_found
    if expected_found:
        assert data["name"] == must_contain
        assert "config.json" in data["top_files"]


def test_api_relaxed_list_finds_job_done(client, _isolated_paths):
    """Doit lister uniquement les matériaux dont le vc-relax.out contient JOB DONE."""
    # 1 matériau terminé (JOB DONE)
    good = _isolated_paths["inputs"] / "DoneMat"
    good.mkdir(parents=True, exist_ok=True)
    (good / "DoneMat.vc-relax.out").write_text(FAKE_VCRELAX_OUT)
    # 1 matériau inachevé
    bad = _isolated_paths["inputs"] / "NotDoneMat"
    bad.mkdir(parents=True, exist_ok=True)
    (bad / "NotDoneMat.vc-relax.out").write_text("running...")

    resp = client.get("/api/relaxed/list")
    assert resp.status_code == 200
    data = resp.get_json()
    names = [item["material"] for item in data["items"]]
    assert "DoneMat" in names
    assert "NotDoneMat" not in names
    assert data["count"] == len(names)


def test_api_relaxed_upload_saves_json_when_job_done(client, _isolated_paths):
    mat = "ValidMat"
    resp = _post(client, "/api/relaxed/upload",
                 {"material": mat, "content": FAKE_VCRELAX_OUT})
    assert resp.status_code == 200
    data = resp.get_json()
    assert data["ok"] is True
    saved = _isolated_paths["inputs"] / mat / f"{mat}.vc-relax.out"
    assert saved.is_file()
    struct = json.loads((_isolated_paths["inputs"] / mat / f"{mat}.structure.json").read_text())
    assert struct["nat"] == 2
    assert struct["ntyp"] == 1
    assert struct["cell_parameters"][0][0] == pytest.approx(0.987654321)


@pytest.mark.parametrize("material", ["", "../evil", "name with spaces", "name/with/slash"])
def test_api_relaxed_upload_rejects_invalid_material_name(client, material):
    resp = _post(client, "/api/relaxed/upload",
                 {"material": material, "content": FAKE_VCRELAX_OUT})
    assert resp.status_code == 400, f"matériau {material!r} aurait dû être rejeté"
    assert resp.get_json()["ok"] is False


def test_api_relaxed_upload_rejects_no_jobb_done(client):
    resp = _post(client, "/api/relaxed/upload",
                 {"material": "RunningMat", "content": "in progress"})
    assert resp.status_code == 400
    assert "JOB DONE" in resp.get_json()["error"]


@pytest.mark.parametrize("name", [
    "Nb.upf",
    "Test_NC.UPF",           # extension en majuscules OK
    "Nb-v1.0.upf",
])
def test_api_pseudo_upload_accepts_valid_name(client, _isolated_paths, name):
    resp = _post(client, "/api/pseudo/upload",
                 {"name": name, "content": FAKE_UPF_NC})
    assert resp.status_code == 200, f"{name!r} aurait dû être accepté"
    data = resp.get_json()
    assert data["ok"] is True
    assert data["kind"] == "NC"   # détecté NC alors qu'on a uploadé un contenu NC
    saved = _isolated_paths["pseudos"] / name
    assert saved.is_file()


@pytest.mark.parametrize("name", [
    "../etc/passwd",       # path traversal
    "evil.sh",             # mauvaise extension
    "no_extension",
    ".upf",                # vide
    "",                    # vide
    "../../pseudos/X.upf",
])
def test_api_pseudo_upload_rejects_invalid_name(client, _isolated_paths, name):
    resp = _post(client, "/api/pseudo/upload",
                 {"name": name, "content": FAKE_UPF_NC})
    assert resp.status_code == 400, f"{name!r} aurait dû être rejeté"
    assert resp.get_json()["ok"] is False


def test_api_pseudo_upload_warns_on_paw(client, _isolated_paths):
    """Upload d'un pseudo PAW → warning 'incompatible avec ph.x'."""
    resp = _post(client, "/api/pseudo/upload",
                 {"name": "Nb_PAW.upf", "content": FAKE_UPF_PAW})
    assert resp.status_code == 200
    data = resp.get_json()
    assert data["kind"] == "PAW"
    assert data["warning"] is not None
    assert "ph.x" in data["warning"]


def test_api_pseudo_upload_rejects_empty_content(client):
    resp = _post(client, "/api/pseudo/upload",
                 {"name": "Nb.upf", "content": ""})
    assert resp.status_code == 400
    assert resp.get_json()["ok"] is False


def test_api_pseudo_list_returns_uploaded_files(client, _isolated_paths):
    """Liste les pseudos uploadés avec détection NC/PAW/USPP."""
    (_isolated_paths["pseudos"] / "A_NC.upf").write_text(FAKE_UPF_NC)
    (_isolated_paths["pseudos"] / "B_PAW.upf").write_text(FAKE_UPF_PAW)

    resp = client.get("/api/pseudo/list")
    assert resp.status_code == 200
    data = resp.get_json()
    assert data["ok"] is True
    items = {item["name"]: item["kind"] for item in data["items"]}
    assert items.get("A_NC.upf") == "NC"
    assert items.get("B_PAW.upf") == "PAW"


# ════════════════════════════  SECTION 5 : non-régression  ═════════════════════════

def test_endpoints_do_not_500_on_malformed_json(client):
    """Aucun endpoint ne doit retourner 500 sur JSON mal formé (force=True fait leniency)."""
    resp = client.post("/api/grid/validate", data="not-json",
                       content_type="application/json")
    assert 200 <= resp.status_code < 500


def test_api_results_compare_returns_null_when_no_alpha2f_found(client, _isolated_paths):
    """/api/results/compare doit retourner 200 avec classic=None/epw=None si aucun fichier."""
    # _isolated_paths.output est encore vide à ce stade du test
    resp = _post(client, "/api/results/compare", {"material": "GhostMaterial"})
    assert resp.status_code == 200
    data = resp.get_json()
    assert data["ok"] is True
    assert data["classic"] is None
    assert data["epw"] is None


def test_api_materials_search_rejects_missing_material_field(client):
    """Champ `material` absent → 400 (le contrat doit être strict)."""
    resp = _post(client, "/api/materials/search", {})
    assert resp.status_code == 400
    assert resp.get_json()["ok"] is False


def test_api_relaxed_upload_rejects_empty_content(client):
    """Upload vide — doit être refusé tôt (avant l'extraction)."""
    resp = _post(client, "/api/relaxed/upload",
                 {"material": "OkMat", "content": ""})
    assert resp.status_code == 400
    assert "vide" in resp.get_json()["error"].lower()


@pytest.fixture
def _no_real_xcrysden(monkeypatch):
    """
    Aucun test ne doit ouvrir une vraie fenêtre XCrySDen : elle apparaissait
    puis mourait sur le .bxsf temporaire effacé par pytest.
    """
    spawned = []

    class _FakeProc:
        pid = 4242

    def _fake_popen(cmd, **kwargs):
        spawned.append(list(cmd))
        return _FakeProc()

    monkeypatch.setattr(supra_api.subprocess, "Popen", _fake_popen)
    return spawned


def _bxsf_minimal(ef: float = 0.3) -> str:
    """BXSF réduit mais valide (l'API refuse désormais les fichiers sans grille)."""
    return (
        "BEGIN_INFO\n"
        f"  Fermi Energy: {ef}\n"
        "END_INFO\n"
        "BEGIN_BLOCK_BANDGRID_3D\n test\n BEGIN_BANDGRID_3D\n"
        "  1\n  2 2 2\n  0.0 0.0 0.0\n  1.0 0.0 0.0\n  0.0 1.0 0.0\n  0.0 0.0 1.0\n"
        "  BAND:  1\n   0.0 0.1 0.2 0.3 0.4 0.5 0.6 0.7\n"
        " END_BANDGRID_3D\nEND_BLOCK_BANDGRID_3D\n"
    )


def test_api_viz_fermi_surface_finds_bxsf(client, _isolated_paths, _no_real_xcrysden):
    out = _isolated_paths["outputs"] / "Nb" / "classic"
    out.mkdir(parents=True, exist_ok=True)
    (out / "Nb.bxsf").write_text(_bxsf_minimal(), encoding="utf-8")

    resp = _post(client, "/api/viz/fermi-surface", {"material": "Nb"})
    assert resp.status_code == 200
    body = resp.get_json()
    assert body["ok"] is True
    assert "Nb.bxsf" in body["bxsf_path"]
    assert "xcrysden" in body["command"].lower()
    # Le lancement doit viser le fichier demandé, et rien d'autre.
    if _no_real_xcrysden:
        assert _no_real_xcrysden[0][-1].endswith("Nb.bxsf")


def test_api_viz_fermi_surface_refuse_bxsf_sans_grille(
    client, _isolated_paths, _no_real_xcrysden
):
    """fs.x interrompu : pas de fenêtre XCrySDen qui s'ouvre puis meurt."""
    out = _isolated_paths["outputs"] / "Nb" / "classic"
    out.mkdir(parents=True, exist_ok=True)
    (out / "Nb.bxsf").write_text("BEGIN_INFO\nEND_INFO\n", encoding="utf-8")

    resp = _post(client, "/api/viz/fermi-surface", {"material": "Nb"})
    assert resp.status_code == 422
    body = resp.get_json()
    assert body["ok"] is False
    assert "BANDGRID_3D" in body["error"]
    assert _no_real_xcrysden == [], "XCrySDen ne doit pas être lancé"


def test_api_viz_fermi_surface_headless_ne_pretend_pas_lancer(
    client, _isolated_paths, monkeypatch
):
    """Serveur sans écran (SSH) : pas de faux « XCrySDen lancé »."""
    out = _isolated_paths["outputs"] / "Nb" / "classic"
    out.mkdir(parents=True, exist_ok=True)
    (out / "Nb.bxsf").write_text(_bxsf_minimal(), encoding="utf-8")
    monkeypatch.setattr(supra_api.shutil, "which", lambda _name: "/usr/bin/xcrysden")
    monkeypatch.delenv("DISPLAY", raising=False)
    monkeypatch.delenv("WAYLAND_DISPLAY", raising=False)

    body = _post(client, "/api/viz/fermi-surface", {"material": "Nb"}).get_json()
    assert body["ok"] is True
    assert body["launched"] is False
    assert body["headless"] is True
    assert "DISPLAY" in (body["launch_error"] or "")
    # Le chemin reste exploitable depuis le PC distant.
    assert "Nb.bxsf" in body["bxsf_path"]


def test_api_viz_fermi_surface_missing_returns_404(client, _isolated_paths):
    resp = _post(client, "/api/viz/fermi-surface", {"material": "NoSuchMat"})
    assert resp.status_code == 404


# ════════════════════════════  Reprise ph.x / pw.x  ════════════════════════════


@pytest.fixture
def _fake_qe_bin(monkeypatch, tmp_path):
    """Binaires factices pour que /api/run passe la gate QE_BIN_DIR."""
    bindir = tmp_path / "qe_bin"
    bindir.mkdir()
    for name in ("pw.x", "ph.x", "q2r.x", "matdyn.x", "epw.x", "alpha2f.x"):
        exe = bindir / name
        exe.write_text("#!/bin/sh\necho stub\n", encoding="utf-8")
        exe.chmod(0o755)
    monkeypatch.setattr(supra_api, "QE_BIN_DIR", bindir)
    for key in list(supra_api.QE_PROGRAMS.keys()):
        p = bindir / key
        if p.is_file():
            supra_api.QE_PROGRAMS[key] = p
    yield bindir


def _write_ph_resume_tree(out: Path, prefix: str = "Nb") -> None:
    ctrl = out / "_ph0" / f"{prefix}.phsave" / "control_ph.xml"
    ctrl.parent.mkdir(parents=True, exist_ok=True)
    ctrl.write_text("<control></control>", encoding="utf-8")
    (out / f"{prefix}.ph.out").write_text("     Calculation interrupted\n", encoding="utf-8")


def test_run_resume_ph_rejects_without_recover(client, _isolated_paths, _fake_qe_bin):
    out = _isolated_paths["outputs"] / "Nb"
    out.mkdir(parents=True, exist_ok=True)
    _write_ph_resume_tree(out)
    inp = _isolated_paths["inputs"] / "Nb" / "Nb.ph.in"
    inp.parent.mkdir(parents=True, exist_ok=True)
    inp.write_text(
        "&INPUTPH\n    prefix = 'Nb'\n    outdir = './'\n    ldisp = .true.\n/\n",
        encoding="utf-8",
    )
    resp = _post(
        client,
        "/api/run",
        {
            "program": "ph.x",
            "input": "inputs/Nb/Nb.ph.in",
            "output": "outputs/Nb/Nb.ph.out",
            "workdir": "outputs/Nb",
            "append_output": True,
        },
    )
    assert resp.status_code == 400
    assert "recover" in resp.get_json()["error"].lower()


def test_run_resume_ph_accepts_sibling_classic_out(client, _isolated_paths, _fake_qe_bin, monkeypatch):
    """WF2 EPW : .out partiel dans classic/, output demandé dans epw/."""
    def _noop_launch(job_id, *args, **kwargs):
        supra_api.JOBS[job_id].update(status='completed', progress=100)
        supra_api._job_slots.release()

    monkeypatch.setattr(supra_api, "_launch_in_background", _noop_launch)

    out = _isolated_paths["outputs"] / "Nb"
    out.mkdir(parents=True, exist_ok=True)
    _write_ph_resume_tree(out)
    classic_out = out / "classic"
    classic_out.mkdir(parents=True, exist_ok=True)
    (out / "Nb.ph.out").unlink(missing_ok=True)
    (classic_out / "Nb.ph.out").write_text("partial\n", encoding="utf-8")

    inp = _isolated_paths["inputs"] / "Nb" / "epw" / "Nb.ph.in"
    inp.parent.mkdir(parents=True, exist_ok=True)
    inp.write_text(
        "&INPUTPH\n    prefix = 'Nb'\n    outdir = './'\n"
        "    recover = .true.\n    ldisp = .true.\n/\n",
        encoding="utf-8",
    )
    resp = _post(
        client,
        "/api/run",
        {
            "program": "ph.x",
            "input": "inputs/Nb/epw/Nb.ph.in",
            "output": "outputs/Nb/epw/Nb.ph.out",
            "workdir": "outputs/Nb",
            "append_output": True,
        },
    )
    assert resp.status_code == 200, resp.get_data(as_text=True)
    job_id = resp.get_json().get("job_id")
    out_written = Path(supra_api.JOBS[job_id]["output"])
    assert out_written.as_posix().endswith("outputs/Nb/epw/Nb.ph.out")
    epw_out = out / "epw" / "Nb.ph.out"
    assert epw_out.is_file()
    assert "partial" in epw_out.read_text(encoding="utf-8")


def test_run_resume_ph_accepts_with_recover(client, _isolated_paths, _fake_qe_bin, monkeypatch):
    def _noop_launch(job_id, *args, **kwargs):
        supra_api.JOBS[job_id].update(status='completed', progress=100)
        supra_api._job_slots.release()

    monkeypatch.setattr(supra_api, "_launch_in_background", _noop_launch)

    out = _isolated_paths["outputs"] / "Nb"
    out.mkdir(parents=True, exist_ok=True)
    _write_ph_resume_tree(out)
    inp = _isolated_paths["inputs"] / "Nb" / "Nb.ph.in"
    inp.parent.mkdir(parents=True, exist_ok=True)
    inp.write_text(
        "&INPUTPH\n    prefix = 'Nb'\n    outdir = './'\n"
        "    recover = .true.\n    ldisp = .true.\n/\n",
        encoding="utf-8",
    )
    resp = _post(
        client,
        "/api/run",
        {
            "program": "ph.x",
            "input": "inputs/Nb/Nb.ph.in",
            "output": "outputs/Nb/Nb.ph.out",
            "workdir": "outputs/Nb",
            "append_output": True,
        },
    )
    assert resp.status_code == 200, resp.get_data(as_text=True)
    assert resp.get_json().get("ok") is True


def test_run_epw_rejects_lsda_with_eliashberg(client, _isolated_paths, _fake_qe_bin, monkeypatch):
    bindir = _fake_qe_bin
    epw = bindir / "epw.x"
    epw.write_bytes(epw.read_bytes() + b"Program EPW v.6.1\n")
    inp = _isolated_paths["inputs"] / "Nb" / "Nb.epw.in"
    inp.parent.mkdir(parents=True, exist_ok=True)
    inp.write_text(
        "&inputepw\n    lsda = 'up'\n    a2f = .true.\n    eliashberg = .true.\n/\n",
        encoding="utf-8",
    )
    resp = _post(
        client,
        "/api/run",
        {
            "program": "epw.x",
            "input": "inputs/Nb/Nb.epw.in",
            "output": "outputs/Nb/Nb.epw.out",
            "workdir": "outputs/Nb",
        },
    )
    assert resp.status_code == 400
    assert "eliashberg" in resp.get_json()["error"].lower()


def test_health_reports_epw_version(client, monkeypatch):
    monkeypatch.setattr(supra_api, "_detect_epw_version", lambda: "6.1")
    resp = client.get("/health")
    assert resp.status_code == 200
    data = resp.get_json()
    assert data.get("epw_version") == "6.1"
    assert data.get("epw_61_ok") is True


def test_run_pw_blocked_when_ph_x_running(client, _isolated_paths, _fake_qe_bin, monkeypatch):
    inp = _isolated_paths["inputs"] / "Nb" / "Nb.nscf.in"
    inp.parent.mkdir(parents=True, exist_ok=True)
    inp.write_text("&CONTROL\n    calculation = 'nscf'\n/\n", encoding="utf-8")
    out = _isolated_paths["outputs"] / "Nb" / "Nb.nscf.out"
    out.parent.mkdir(parents=True, exist_ok=True)
    monkeypatch.setattr(supra_api, "_pids_for_qe_program", lambda p: [99999] if p == "ph.x" else [])

    resp = _post(
        client,
        "/api/run",
        {
            "program": "pw.x",
            "input": "inputs/Nb/Nb.nscf.in",
            "output": "outputs/Nb/Nb.nscf.out",
            "workdir": "outputs/Nb",
        },
    )
    assert resp.status_code == 409
    assert "ph.x" in resp.get_json()["error"]


def test_out_flags_ignores_errors_before_resume(tmp_path):
    out = tmp_path / "Nb.ph.out"
    out.write_text(
        "Error in routine read_control_ph (1):\n wrong elph\n stopping ...\n"
        "     ===== Supra-QE reprise 12 Dec 2026 13:44:55 (ph.x) =====\n"
        "     Program PHONON v.7.6 starts on 12Dec2026 at 13:44:57\n"
        "     Calculation of q =    0.0000000   0.0000000   0.5000000\n",
        encoding="utf-8",
    )
    done, err, kind = supra_api._out_flags(out)
    assert not done
    assert err is False
    assert kind is None


def test_out_flags_disk_full_enospc(tmp_path):
    out = tmp_path / "Nb.ph.out"
    out.write_text(
        "     Program PHONON v.7.6 starts on 16Dec2026 at 14:50:00\n"
        "     Calculation of q =    0.0000000   0.7500000  -0.2500000\n"
        "     Error in routine davcio (21):\n"
        '     error writing file "/tmp/Nb.bar2"\n'
        "     forrtl: No space left on device\n"
        "     stopping ...\n",
        encoding="utf-8",
    )
    done, err, kind = supra_api._out_flags(out)
    assert not done
    assert err is True
    assert kind == "disk_full"


def test_ph_slice_incomplete_last_q_not_full_grid():
    seg = (
        "        1 /  13 q-points for this run, from  8 to  8:\n"
        "     Calculation of q =    0.0000000   0.0000000   0.5000000\n"
        "   JOB DONE.\n"
    )
    assert supra_api._ph_slice_incomplete(seg) is True
    full = (
        "        5 /  13 q-points for this run, from  9 to 13:\n"
        "   JOB DONE.\n"
    )
    assert supra_api._ph_slice_incomplete(full) is False
    assert supra_api._ph_slice_incomplete("   JOB DONE.\n") is False


def test_file_stat_ph_slice_job_done_not_step_done(client, _isolated_paths):
    """JOB DONE last_q=8/13 : le job QE a fini, l'étape ph.x de la chaîne non."""
    out = _isolated_paths["outputs"] / "Nb" / "epw" / "Nb.ph.out"
    out.parent.mkdir(parents=True, exist_ok=True)
    out.write_text(
        "     ===== Supra-QE reprise 16 Dec 2026 09:01:54 (ph.x) =====\n"
        "     Program PHONON v.7.6 starts on 16Dec2026 at  9:01:55\n"
        "        1 /  13 q-points for this run, from  8 to  8:\n"
        "     Calculation of q =    0.0000000   0.0000000   0.5000000\n"
        "   JOB DONE.\n",
        encoding="utf-8",
    )
    done_proc, err, kind = supra_api._out_flags(out)
    assert done_proc is True
    assert err is False
    assert kind is None
    info = _post(client, "/api/file/stat",
                 {"path": "outputs/Nb/epw/Nb.ph.out"}).get_json()["results"][
                     "outputs/Nb/epw/Nb.ph.out"]
    assert info["job_done"] is False
    assert info.get("ph_slice_done") is True


def test_out_flags_ignores_job_done_before_new_pw_run(tmp_path):
    """Un SCF relancé en append ne doit pas hériter du JOB DONE précédent."""
    out = tmp_path / "Nb.scf.out"
    out.write_text(
        "     Program PWSCF v.7.6 starts on  2Dec2026 at 10:00:00\n"
        "     JOB DONE.\n"
        "     Program PWSCF v.7.6 starts on 12Dec2026 at 13:00:01\n"
        "     Self-consistent Calculation\n",
        encoding="utf-8",
    )
    done, err, kind = supra_api._out_flags(out)
    assert not done
    assert err is False
    assert kind is None


def test_out_flags_finds_resume_marker_beyond_tail_window(tmp_path):
    """Journal de plusieurs Mo : l'erreur d'avant la reprise reste ignorée."""
    out = tmp_path / "Nb.ph.out"
    out.write_text(
        "Error in routine read_control_ph (1):\n wrong elph\n stopping ...\n"
        "     ===== Supra-QE reprise 12 Dec 2026 13:44:55 (ph.x) =====\n"
        "     Program PHONON v.7.6 starts on 12Dec2026 at 13:44:57\n"
        + ("     iter #   1 total cpu time : 10.0 secs\n" * 40000),
        encoding="utf-8",
    )
    assert out.stat().st_size > supra_api._STAT_TAIL_BYTES
    done, err, kind = supra_api._out_flags(out)
    assert not done
    assert err is False
    assert kind is None


def test_file_stat_flags_truncated_path_list():
    client = supra_api.app.test_client()
    paths = [f"outputs/none_{i}.out" for i in range(supra_api._STAT_MAX_PATHS + 5)]
    body = client.post("/api/file/stat", json={"paths": paths}).get_json()
    assert body["ok"] is True
    assert body["truncated"] is True
    assert len(body["results"]) == supra_api._STAT_MAX_PATHS

    body = client.post("/api/file/stat", json={"paths": paths[:3]}).get_json()
    assert body["truncated"] is False


def test_qe_running_reports_partial_proc_scan(monkeypatch):
    """Scan /proc incomplet : l'interface doit savoir que « rien » n'est fiable."""
    def _no_pids(_program):
        supra_api._probe_mark_partial()
        return []

    monkeypatch.setattr(supra_api, "_pids_for_qe_program", _no_pids)
    client = supra_api.app.test_client()
    resp = client.post("/api/qe/running", json={"outputs": [], "programs": ["ph.x"]})
    body = resp.get_json()
    assert body["ok"] is True
    assert body["probe_partial"] is True
    assert body["programs"]["ph.x"]["alive"] is False


def test_qe_running_full_scan_not_partial():
    client = supra_api.app.test_client()
    resp = client.post("/api/qe/running", json={"outputs": [], "programs": []})
    assert resp.get_json()["probe_partial"] is False


def test_qe_wrap_cmd_uses_stbuf_when_available(monkeypatch):
    monkeypatch.setattr(supra_api.shutil, "which", lambda name: "/usr/bin/stdbuf" if name == "stdbuf" else None)
    wrapped = supra_api._wrap_qe_cmd(["/bin/ph.x"])
    assert wrapped[0] == "/usr/bin/stdbuf"
    assert wrapped[-1] == "/bin/ph.x"


def test_qe_wrap_cmd_unlimited_stack_for_epw(monkeypatch):
    monkeypatch.setattr(supra_api.shutil, "which", lambda name: None)
    wrapped = supra_api._wrap_qe_cmd(["/bin/epw.x"], unlimited_stack=True)
    assert wrapped[0] == "bash"
    assert "ulimit -s unlimited" in wrapped[2]
    assert wrapped[-1] == "/bin/epw.x"


def test_process_snapshot_own_pid():
    snap = supra_api._process_snapshot(os.getpid())
    assert snap.get("state") in ("R", "S", "D", "I")
    assert snap.get("rss_kb", 0) > 0


def test_validate_ph_fresh_blocked_when_ph0_without_recover(_isolated_paths):
    wd = _isolated_paths["outputs"] / "Nb"
    wd.mkdir(parents=True, exist_ok=True)
    _write_ph_resume_tree(wd)
    inp = _isolated_paths["inputs"] / "Nb" / "Nb.ph.in"
    inp.parent.mkdir(parents=True, exist_ok=True)
    inp.write_text(
        "&INPUTPH\n    prefix = 'Nb'\n    outdir = './'\n    ldisp = .true.\n/\n",
        encoding="utf-8",
    )
    out_path = wd / "Nb.ph.out"
    err = supra_api._validate_qe_resume_launch(
        "ph.x", inp, wd, out_path, append_output=False,
    )
    assert err is not None
    assert "_ph0" in err


def test_qe_stop_unknown_program(client):
    resp = client.post("/api/qe/stop", json={"programs": ["not-a-qe.x"]})
    assert resp.status_code == 400
    assert resp.get_json()["ok"] is False


def test_qe_stop_no_running_process(client):
    resp = client.post("/api/qe/stop", json={"programs": ["lambda.x"]})
    assert resp.status_code == 200
    body = resp.get_json()
    assert body["ok"] is True
    assert body["signal_sent"] is False
    assert body["pids"] == []


def test_qe_stop_kills_session_of_detected_binary(client, monkeypatch):
    """Intel MPI : tuer la session, pas seulement le PGID du lanceur."""
    import subprocess
    import time as _time

    proc = subprocess.Popen(
        ["sleep", "60"],
        start_new_session=True,
        stdout=subprocess.DEVNULL,
        stderr=subprocess.DEVNULL,
    )
    monkeypatch.setattr(
        supra_api, "_pids_for_qe_program",
        lambda prog: [proc.pid] if prog == "ph.x" else [],
    )
    try:
        resp = client.post("/api/qe/stop", json={"programs": ["ph.x"]})
        assert resp.status_code == 200
        body = resp.get_json()
        assert body["ok"] is True
        assert body["signal_sent"] is True
        assert proc.pid in body["pids"]
        try:
            proc.wait(timeout=5)
        except subprocess.TimeoutExpired:
            proc.kill()
            pytest.fail("sleep n'a pas été tué par /api/qe/stop")
        _time.sleep(0.05)
    finally:
        if proc.poll() is None:
            try:
                proc.kill()
            except OSError:
                pass


def _epw_pp_tree(paths, *, dyn=False, dvscf=False):
    out = paths["outputs"] / "Nb"
    (out / "_ph0" / "Nb.phsave").mkdir(parents=True, exist_ok=True)
    (out / "_ph0" / "Nb.phsave" / "control_ph.xml").write_text(
        "<NUMBER_OF_Q_POINTS>\n  2\n", encoding="utf-8",
    )
    (out / "_ph0" / "Nb.phsave" / "dynmat.1.0.xml").write_text("<xml/>", encoding="utf-8")
    if dyn:
        (out / "Nb.dyn0").write_text("2\n", encoding="utf-8")
        (out / "Nb.dyn1").write_text("dyn", encoding="utf-8")
        (out / "Nb.dyn2").write_text("dyn", encoding="utf-8")
    if dvscf:
        (out / "_ph0" / "Nb.dvscf1").write_bytes(b"\0\0")
        q2 = out / "_ph0" / "Nb.q_2"
        q2.mkdir(parents=True, exist_ok=True)
        (q2 / "Nb.dvscf1").write_bytes(b"\0\0")
    return out


def test_epw_pp_rejects_missing_dyn_without_running_script(
    client, _isolated_paths, monkeypatch,
):
    """Sans dyn/dvscf : 409 français, pp.py ne tourne pas (rm *wfc* dangereux)."""
    _epw_pp_tree(_isolated_paths)
    fake = _isolated_paths["tmp"] / "pp.py"
    fake.write_text("raise SystemExit('should not run')\n", encoding="utf-8")
    monkeypatch.setattr(supra_api, "_find_pp_py", lambda: fake)

    def _boom(*_a, **_k):
        raise AssertionError("pp.py ne doit pas partir si dyn/dvscf manquent")

    monkeypatch.setattr(supra_api.subprocess, "run", _boom)
    resp = _post(client, "/api/run/epw_pp", {"workdir": "outputs/Nb", "prefix": "Nb"})
    assert resp.status_code == 409
    body = resp.get_json()
    assert body["ok"] is False
    assert body["error_kind"] == "missing_ph_files"
    assert "dyn1" in body["missing"]
    assert "dvscf" in body["missing"]
    assert "No dyn0" in body["error"] or "dyn0" in body["error"]
    assert "pp.py n'a pas été lancé" in body["error"]


def test_epw_pp_ok_when_dyn_dvscf_and_save_filled(
    client, _isolated_paths, monkeypatch,
):
    out = _epw_pp_tree(_isolated_paths, dyn=True, dvscf=True)

    def _boom(*_a, **_k):
        raise AssertionError("pp.py amont ne doit pas tourner (rm *wfc*)")

    monkeypatch.setattr(supra_api.subprocess, "run", _boom)
    resp = _post(client, "/api/run/epw_pp", {"workdir": "outputs/Nb", "prefix": "Nb"})
    assert resp.status_code == 200
    body = resp.get_json()
    assert body["ok"] is True
    assert body["save_dyn"] == 2
    assert body["save_dvscf"] == 2
    assert (out / "save" / "Nb.dyn_q1").is_file()
    assert (out / "save" / "Nb.dvscf_q2").is_file()


def test_epw_pp_accepts_prefix_dot_fildvscf_name(client, _isolated_paths, monkeypatch):
    """fildvscf='Nb.dvscf' → ph.x écrit _ph0/Nb.Nb.dvscf1, pas Nb.dvscf1."""
    out = _epw_pp_tree(_isolated_paths)
    (out / "matdyn0").write_text("2\n2\n 0 0 0\n 0 0 0.5\n", encoding="utf-8")
    (out / "matdyn1").write_text("Dynamical matrix file\n", encoding="utf-8")
    (out / "matdyn2").write_text("Dynamical matrix file\n", encoding="utf-8")
    (out / "_ph0" / "Nb.Nb.dvscf1").write_bytes(b"\0\0")
    q2 = out / "_ph0" / "Nb.q_2"
    q2.mkdir(parents=True, exist_ok=True)
    (q2 / "Nb.Nb.dvscf1").write_bytes(b"\0\0")
    monkeypatch.setattr(
        supra_api.subprocess, "run",
        lambda *_a, **_k: (_ for _ in ()).throw(AssertionError("no pp.py")),
    )
    resp = _post(client, "/api/run/epw_pp", {"workdir": "outputs/Nb", "prefix": "Nb"})
    assert resp.status_code == 200, resp.get_json()
    body = resp.get_json()
    assert body["save_dyn"] == 2
    assert body["save_dvscf"] == 2
    assert (out / "save" / "Nb.dvscf_q1").is_file()
    assert (out / "save" / "Nb.dvscf_q2").is_file()


def test_epw_pp_accepts_matdyn_and_aldv_names(client, _isolated_paths, monkeypatch):
    out = _epw_pp_tree(_isolated_paths)
    (out / "matdyn0").write_text("2\n13\n", encoding="utf-8")
    (out / "matdyn1").write_text("Dynamical matrix file\n", encoding="utf-8")
    (out / "matdyn2").write_text("Dynamical matrix file\n", encoding="utf-8")
    (out / "_ph0" / "Nb.aldv1").write_bytes(b"\0\0")
    q2 = out / "_ph0" / "Nb.q_2"
    q2.mkdir(parents=True, exist_ok=True)
    (q2 / "Nb.aldv1").write_bytes(b"\0\0")
    monkeypatch.setattr(supra_api.subprocess, "run", lambda *_a, **_k: (_ for _ in ()).throw(AssertionError("no pp.py")))
    resp = _post(client, "/api/run/epw_pp", {"workdir": "outputs/Nb", "prefix": "Nb"})
    assert resp.status_code == 200
    assert resp.get_json()["save_dyn"] == 2
    assert resp.get_json()["save_dvscf"] == 2


def test_epw_pp_incomplete_grid_is_not_success(client, _isolated_paths):
    _epw_pp_tree(_isolated_paths, dyn=True, dvscf=False)
    ( _isolated_paths["outputs"] / "Nb" / "_ph0" / "Nb.dvscf1").write_bytes(b"\0\0")
    resp = _post(client, "/api/run/epw_pp", {"workdir": "outputs/Nb", "prefix": "Nb"})
    assert resp.status_code == 409
    body = resp.get_json()
    assert body["ok"] is False
    assert body["error_kind"] == "missing_ph_files"


def test_dyn_pattern_to_phi_matches_qe_layout():
    """phi[icart,jcart,na,nb] = (u dyn u†)[3*na+icart, 3*nb+jcart]."""
    import numpy as np
    import supra_dyn_rebuild as SDYN
    u = np.eye(6, dtype=np.complex128)
    dyn = (np.arange(36, dtype=np.float64).reshape(6, 6)
           + 1j * np.arange(36, dtype=np.float64)[::-1].reshape(6, 6))
    phi = SDYN.dyn_pattern_to_phi(u, dyn)
    assert phi[0, 1, 0, 0] == dyn[0, 1]
    assert phi[2, 0, 1, 0] == dyn[5, 0]
    assert phi[1, 2, 1, 1] == dyn[4, 5]


def test_epw_pp_adopts_classic_matdyn_from_inputs_workdir(
    client, _isolated_paths, monkeypatch,
):
    """ph.x classic écrivait matdynN dans inputs/<mat>/classic/ : on les ramène au outdir."""
    out = _epw_pp_tree(_isolated_paths)
    (out / "matdyn0").write_text("2\n2\n 0 0 0\n 0 0 0.5\n", encoding="utf-8")
    classic = _isolated_paths["inputs"] / "Nb" / "classic"
    classic.mkdir(parents=True, exist_ok=True)
    (classic / "matdyn1").write_text("Dynamical matrix file\n", encoding="utf-8")
    (classic / "matdyn2").write_text("Dynamical matrix file\n", encoding="utf-8")
    (out / "_ph0" / "Nb.aldv1").write_bytes(b"\0\0")
    q2 = out / "_ph0" / "Nb.q_2"
    q2.mkdir(parents=True, exist_ok=True)
    (q2 / "Nb.aldv1").write_bytes(b"\0\0")
    monkeypatch.setattr(
        supra_api.subprocess, "run",
        lambda *_a, **_k: (_ for _ in ()).throw(AssertionError("pas de pp.py")),
    )
    resp = _post(client, "/api/run/epw_pp", {"workdir": "outputs/Nb", "prefix": "Nb"})
    assert resp.status_code == 200, resp.get_json()
    body = resp.get_json()
    assert body["save_dyn"] == 2
    assert (out / "matdyn1").is_file()
    assert (out / "save" / "Nb.dyn_q1").is_file()


def test_epw_pp_rebuilds_missing_matdyn_from_phsave(
    client, _isolated_paths, monkeypatch,
):
    """dvscf OK + dynmat XML : reconstruire matdynN, sans pp.py ni ph.x."""
    out = _epw_pp_tree(_isolated_paths)
    (out / "matdyn0").write_text("2\n2\n  0 0 0\n  0 0 0.5\n", encoding="utf-8")
    (out / "_ph0" / "Nb.aldv1").write_bytes(b"\0\0")
    q2 = out / "_ph0" / "Nb.q_2"
    q2.mkdir(parents=True, exist_ok=True)
    (q2 / "Nb.aldv1").write_bytes(b"\0\0")
    fake_q2q = _isolated_paths["tmp"] / "q2qstar.x"
    fake_q2q.write_text("#!/bin/sh\n", encoding="utf-8")
    fake_q2q.chmod(0o755)
    monkeypatch.setitem(supra_api.QE_PROGRAMS, "q2qstar.x", fake_q2q)

    def _fake_rebuild(workdir, prefix, missing, q2qstar, **_kw):
        done = []
        for iq in missing:
            (workdir / f"matdyn{iq}").write_text("Dynamical matrix file\n", encoding="utf-8")
            done.append(int(iq))
        return done

    monkeypatch.setattr(supra_api.SDYN, "rebuild_missing_fildyn", _fake_rebuild)
    monkeypatch.setattr(
        supra_api.subprocess, "run",
        lambda *_a, **_k: (_ for _ in ()).throw(AssertionError("pas de pp.py")),
    )
    resp = _post(client, "/api/run/epw_pp", {"workdir": "outputs/Nb", "prefix": "Nb"})
    assert resp.status_code == 200
    body = resp.get_json()
    assert body["ok"] is True
    assert body["save_dyn"] == 2
    assert body["save_dvscf"] == 2
    assert body["rebuilt_dyn"] == [1, 2]

