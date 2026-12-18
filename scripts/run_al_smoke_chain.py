#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""Smoke DFT Al FCC : WF1 + WF2 à P=0, puis WF2 à 10 GPa si le P=0 reste raisonnable.

Grilles volontairement minuscules (q=2³, EPW nkf=6³) — boucle l'interface,
pas une Tᶜ publiable. Ne touche pas outputs/Nb.
"""
from __future__ import annotations

import json
import os
import shutil
import subprocess
import sys
import time
import urllib.error
import urllib.request
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
API = os.environ.get("SUPRA_API", "http://127.0.0.1:8765")
LOG = Path(os.environ.get("AL_SMOKE_LOG", str(ROOT / "logs" / "al_smoke_chain.log")))
PSEUDO_SRC = Path.home() / "generation_pseudos/pseudos/import_catalog/Al_oncv.UPF"
PSEUDO_DST = ROOT / "pseudos" / "Al_oncv.UPF"
PH_BUDGET_S = int(os.environ.get("AL_PH_BUDGET_S", "1500"))  # 25 min
FORCE_PRESSURE = os.environ.get("AL_FORCE_PRESSURE", "1") not in ("0", "false", "no")

sys.path.insert(0, str(ROOT / "api"))


def log(msg: str) -> None:
    LOG.parent.mkdir(parents=True, exist_ok=True)
    line = f"{time.strftime('%H:%M:%S')}  {msg}"
    print(line, flush=True)
    with LOG.open("a", encoding="utf-8") as fh:
        fh.write(line + "\n")


def api(method: str, path: str, body=None, timeout=120):
    data = None
    headers = {"Accept": "application/json"}
    if body is not None:
        data = json.dumps(body).encode("utf-8")
        headers["Content-Type"] = "application/json"
    req = urllib.request.Request(API + path, data=data, headers=headers, method=method)
    try:
        with urllib.request.urlopen(req, timeout=timeout) as resp:
            raw = resp.read().decode("utf-8")
            return json.loads(raw) if raw else {}
    except urllib.error.HTTPError as e:
        raw = e.read().decode("utf-8", errors="replace")
        try:
            payload = json.loads(raw)
        except json.JSONDecodeError:
            payload = {"error": raw}
        payload["http"] = e.code
        payload["ok"] = False
        return payload


def generate_bundle(params: dict) -> dict:
    env = os.environ.copy()
    env["AL_JSON"] = json.dumps(params)
    script = r"""
const fs = require('fs');
const vm = require('vm');
const src = fs.readFileSync('interface/supra_inputs.js', 'utf8');
const ctx = { console };
vm.createContext(ctx);
vm.runInContext(src, ctx);
const p = JSON.parse(process.env.AL_JSON);
const wf = p.method || 'epw';
const files = ctx.SupraInputs.genererFichiersWorkflow(p, wf);
const out = {};
for (const [k, v] of Object.entries(files)) {
  if (v && v.content) out[k] = { name: v.name, content: v.content };
}
process.stdout.write(JSON.stringify(out));
"""
    r = subprocess.run(
        ["node", "-e", script],
        cwd=ROOT,
        capture_output=True,
        text=True,
        env=env,
    )
    if r.returncode != 0:
        raise RuntimeError(r.stderr or r.stdout or f"node exit {r.returncode}")
    return json.loads(r.stdout)


def base_params(material: str, outdir: Path, pressure_gpa: float = 0) -> dict:
    return {
        "material": material,
        "prefix": "Al",
        "method": "epw",
        "outdir": str(outdir) + "/",
        "pseudo_dir": str(ROOT / "pseudos") + "/",
        "ibrav": 2,
        "nat": 1,
        "ntyp": 1,
        "ecutwfc": 40,
        "ecutrho": 160,
        "celldm": [7.652, 0, 0, 0, 0, 0],
        "alat": 7.652,
        "species": [{"symbol": "Al", "mass": 26.9815, "pseudo": "Al_oncv.UPF"}],
        "positions": [{"sym": "Al", "x": 0, "y": 0, "z": 0}],
        "atomic_positions_units": "crystal",
        "k_scf": [4, 4, 4],
        "k_nscf": [8, 8, 8],
        "k_nscf_epw": [4, 4, 4],
        "q_phonon": [2, 2, 2],
        "k_fine_epw": [6, 6, 6],
        "q_fine_epw": [6, 6, 6],
        "nbnd": 12,
        "smearing": "mv",
        "degauss": 0.02,
        "conv_thr_scf": 1e-8,
        "conv_thr_nscf": 1e-8,
        "tr2_ph": 1e-12,
        "epw_nstemp": 8,
        "epw_temp_max": 8.0,
        "epw_wscut": 1.0,
        "epw_aniso": False,
        "pressure_gpa": pressure_gpa,
        "bulk_modulus_gpa": 76,
        "bulk_bp": 4,
        "epw_windows_auto": True,
    }


def write_bundle(material: str, wf: str, files: dict) -> Path:
    inp_dir = ROOT / "inputs" / material / wf
    out_dir = ROOT / "outputs" / material / wf
    inp_dir.mkdir(parents=True, exist_ok=True)
    out_dir.mkdir(parents=True, exist_ok=True)
    for meta in files.values():
        (inp_dir / meta["name"]).write_text(meta["content"], encoding="utf-8")
    src = ROOT / "inputs" / material / wf / f"{material}.scf.in"
    if src.is_file():
        shutil.copy2(src, ROOT / "inputs" / material / f"{material}.scf.in")
    return inp_dir


def out_done(path: Path, program: str) -> bool:
    if not path.is_file():
        return False
    text = path.read_text(encoding="utf-8", errors="replace")[-8000:]
    if "JOB DONE" in text:
        return True
    if program == "epw.x" and "Total program execution" in text:
        return True
    return False


def wait_job(job_id: str, out_path: Path, program: str, timeout_s: int) -> dict:
    t0 = time.time()
    last = ""
    while time.time() - t0 < timeout_s:
        info = api("GET", f"/api/job/{job_id}", timeout=30)
        st = info.get("status") or ""
        if st != last:
            log(f"  job {job_id} → {st}  ({out_path.name})")
            last = st
        if st in ("completed", "error", "cancelled"):
            ok = st == "completed" and out_done(out_path, program)
            if st == "completed" and not ok and out_done(out_path, program) is False:
                # EPW 6.1 : completed API sans JOB DONE
                if program == "epw.x" and out_path.is_file():
                    tail = out_path.read_text(encoding="utf-8", errors="replace")[-4000:]
                    ok = "EPW :" in tail or "Total program execution" in tail
            info["ok_run"] = ok
            info["wall_s"] = time.time() - t0
            return info
        time.sleep(8)
    return {"ok": False, "ok_run": False, "status": "timeout", "wall_s": time.time() - t0}


def run_step(program: str, inp: Path, out: Path, workdir: Path, nprocs: int, timeout_s: int) -> dict:
    if out_done(out, program):
        log(f"SKIP {program} déjà terminé : {out}")
        return {"ok_run": True, "status": "already", "wall_s": 0}
    nprocs_use = 1 if program == "epw.x" else nprocs
    log(f"LANCER {program} np={nprocs_use}  {inp.relative_to(ROOT)} → {out.relative_to(ROOT)}")
    r = api("POST", "/api/run", {
        "program": program,
        "input": str(inp.relative_to(ROOT)),
        "output": str(out.relative_to(ROOT)),
        "nprocs": nprocs_use,
        "nthreads": 1,
        "workdir": str(workdir.relative_to(ROOT)),
    })
    if not r.get("ok"):
        log(f"  ÉCHEC lancement : {r}")
        r["ok_run"] = False
        return r
    job_id = r.get("job_id")
    if not job_id:
        r["ok_run"] = False
        log(f"  pas de job_id : {r}")
        return r
    return wait_job(job_id, out, program, timeout_s)


def gather_epw(workdir: Path) -> dict:
    log(f"Regrouper save/ dans {workdir.relative_to(ROOT)}")
    r = api("POST", "/api/run/epw_pp", {
        "workdir": str(workdir.relative_to(ROOT)),
        "prefix": "Al",
    }, timeout=180)
    log(f"  pp : {r.get('ok')} {r.get('error') or r.get('message') or ''}")
    return r


def run_classic(material: str) -> dict:
    wf = "classic"
    outdir = ROOT / "outputs" / material / wf
    p = base_params(material, outdir, 0 if "P" not in material else 10)
    p["method"] = "classic"
    files = generate_bundle(p)
    write_bundle(material, wf, files)
    times = {}
    steps = [
        ("pw.x", "scf", 900),
        ("pw.x", "nscf", 1200),
        ("ph.x", "ph", 3600),
        ("q2r.x", "q2r", 300),
        ("matdyn.x", "matdyn", 600),
    ]
    for prog, key, tout in steps:
        inp = ROOT / "inputs" / material / wf / files[key]["name"]
        out = outdir / files[key]["name"].replace(".in", ".out")
        info = run_step(prog, inp, out, outdir, nprocs=2, timeout_s=tout)
        times[key] = info
        if not info.get("ok_run"):
            log(f"STOP classic à {key} : {info.get('status')} {info.get('error')}")
            return {"ok": False, "times": times, "failed": key}
    return {"ok": True, "times": times}


def run_epw(material: str, pressure_gpa: float) -> dict:
    wf = "epw"
    outdir = ROOT / "outputs" / material / wf
    p = base_params(material, outdir, pressure_gpa)
    p["method"] = "epw"
    files = generate_bundle(p)
    write_bundle(material, wf, files)
    times = {}
    steps = [
        ("pw.x", "scf", 900),
        ("ph.x", "ph", 3600),
    ]
    for prog, key, tout in steps:
        inp = ROOT / "inputs" / material / wf / files[key]["name"]
        out = outdir / files[key]["name"].replace(".in", ".out")
        info = run_step(prog, inp, out, outdir, nprocs=2, timeout_s=tout)
        times[key] = info
        if not info.get("ok_run"):
            log(f"STOP epw à {key} : {info.get('status')} {info.get('error')}")
            return {"ok": False, "times": times, "failed": key}
    gather_epw(outdir)
    nscf_inp = ROOT / "inputs" / material / wf / files["nscf"]["name"]
    nscf_out = outdir / files["nscf"]["name"].replace(".in", ".out")
    times["nscf"] = run_step("pw.x", nscf_inp, nscf_out, outdir, nprocs=2, timeout_s=1200)
    if not times["nscf"].get("ok_run"):
        return {"ok": False, "times": times, "failed": "nscf"}
    epw_inp = ROOT / "inputs" / material / wf / files["epw"]["name"]
    epw_out = outdir / files["epw"]["name"].replace(".in", ".out")
    times["epw"] = run_step("epw.x", epw_inp, epw_out, outdir, nprocs=1, timeout_s=3600)
    ok = bool(times["epw"].get("ok_run"))
    return {"ok": ok, "times": times, "failed": None if ok else "epw"}


def summarize(times: dict) -> str:
    bits = []
    for k, v in (times or {}).items():
        bits.append(f"{k}={v.get('status')}/{v.get('wall_s', 0):.0f}s")
    return ", ".join(bits)


def main() -> int:
    t_all = time.time()
    log("=== Smoke Al FCC dual-workflow ===")
    h = api("GET", "/health")
    if h.get("status") != "ok":
        log(f"API indisponible : {h}")
        return 2
    if not PSEUDO_SRC.is_file():
        log(f"Pseudo Al ONCV introuvable : {PSEUDO_SRC}")
        return 3
    shutil.copy2(PSEUDO_SRC, PSEUDO_DST)
    log(f"Pseudo copié → {PSEUDO_DST}")

    report = {"classic_P0": None, "epw_P0": None, "epw_P10": None}

    log("--- WF1 classique P=0 ---")
    report["classic_P0"] = run_classic("Al")
    log("classic P=0 : " + summarize(report["classic_P0"].get("times")))

    log("--- WF2 EPW P=0 ---")
    report["epw_P0"] = run_epw("Al", 0)
    log("epw P=0 : " + summarize(report["epw_P0"].get("times")))

    ph_s = 0.0
    for block in (report["classic_P0"], report["epw_P0"]):
        ph_s += float((block.get("times") or {}).get("ph", {}).get("wall_s") or 0)
    do_p = FORCE_PRESSURE and report["epw_P0"].get("ok") and ph_s < PH_BUDGET_S * 2 + 60
    log(f"ph cumulé P=0 = {ph_s:.0f}s  → pression 10 GPa : {'OUI' if do_p else 'NON'}")
    if do_p:
        log("--- WF2 EPW P=10 GPa (dossier Al_P10GPa) ---")
        report["epw_P10"] = run_epw("Al_P10GPa", 10)
        log("epw P=10 : " + summarize(report["epw_P10"].get("times")))
    else:
        log("Pression sautée (P=0 incomplet ou ph trop long).")

    report["wall_s"] = time.time() - t_all
    out_json = ROOT / "logs" / "al_smoke_report.json"
    out_json.write_text(json.dumps(report, indent=2, default=str), encoding="utf-8")
    log(f"Rapport {out_json}  wall={report['wall_s']:.0f}s")
    ok = bool(report["classic_P0"].get("ok") and report["epw_P0"].get("ok"))
    if do_p:
        ok = ok and bool(report["epw_P10"].get("ok"))
    return 0 if ok else 1


if __name__ == "__main__":
    sys.exit(main())
