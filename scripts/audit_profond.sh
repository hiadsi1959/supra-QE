#!/usr/bin/env bash
# ==========================================================================
#  Supra-QE — audit profond (transfert, autre PC, disques, API)
#
#  Usage :
#    ./scripts/audit_profond.sh              # complet (pytest + config + API)
#    ./scripts/audit_profond.sh --transfert  # rapide après AUTO_TRANSFERT
#    ./scripts/audit_profond.sh --no-pytest  # sans tests unitaires
# ==========================================================================
set -euo pipefail

HERE="$(cd "$(dirname "${BASH_SOURCE[0]}")/.." && pwd)"
cd "$HERE"

MODE_TRANSFERT=0
RUN_PYTEST=1

while [[ $# -gt 0 ]]; do
    case "$1" in
        --transfert) MODE_TRANSFERT=1; shift ;;
        --no-pytest) RUN_PYTEST=0; shift ;;
        -h|--help)
            sed -n '3,12p' "$0"
            exit 0
            ;;
        *) echo "[audit] option inconnue : $1" >&2; exit 1 ;;
    esac
done

FAIL=0
warn() { echo "[audit] ⚠️  $*"; }
ok()   { echo "[audit] ✓ $*"; }
err()  { echo "[audit] ✗ $*" >&2; FAIL=1; }

echo ""
echo "  ╔══════════════════════════════════════════════════════════╗"
echo "  ║   Supra-QE — audit profond                               ║"
echo "  ╚══════════════════════════════════════════════════════════╝"
echo "  Projet : $HERE"
echo ""

# ── config.env ───────────────────────────────────────────────────────────
if [[ -f "$HERE/config.env" ]]; then
    ok "config.env présent"
    # shellcheck disable=SC1091
    source "$HERE/config.env"
else
    warn "config.env absent — lance ./configurer.sh"
fi

PORT="${SUPRA_QE_PORT:-8765}"
HOST="${SUPRA_QE_HOST:-127.0.0.1}"
HEALTH_HOST="$HOST"
[[ "$HOST" == "0.0.0.0" || "$HOST" == "::" ]] && HEALTH_HOST="127.0.0.1"

echo ""
echo "  ── Dossiers (choix disque / autre partition) ──"
_check_dir_var() {
    local label="$1" default="$2" val="${3:-}"
    if [[ -n "$val" ]]; then
        echo "    $label = $val"
        if [[ -d "$val" && -w "$val" ]]; then ok "  $label accessible en écriture"; else err "  $label manquant ou non inscriptible"; fi
    else
        echo "    $label = (défaut projet) $default"
        [[ -d "$default" && -w "$default" ]] || err "  $default manquant ou non inscriptible"
    fi
}
_check_dir_var SUPRA_INPUTS_DIR  "$HERE/inputs"  "${SUPRA_INPUTS_DIR:-}"
_check_dir_var SUPRA_OUTPUTS_DIR "$HERE/outputs" "${SUPRA_OUTPUTS_DIR:-}"
_check_dir_var SUPRA_LOGS_DIR    "$HERE/logs"    "${SUPRA_LOGS_DIR:-}"
_check_dir_var SUPRA_TMP_DIR     "$HERE/tmp"     "${SUPRA_TMP_DIR:-}"

if [[ -n "${SUPRA_OUTPUTS_DIR:-}" ]]; then
    ok "Sorties sur disque personnalisé : ${SUPRA_OUTPUTS_DIR}"
    echo "    L’interface peut garder des chemins relatifs outputs/<mat>/… (alias API)."
else
    echo "    Sorties par défaut : $HERE/outputs/"
    echo "    Gros volumes : ./configurer.sh --outputs-dir /mnt/autre-disque/supra-outputs"
fi

# ── Binaires QE ──────────────────────────────────────────────────────────
echo ""
echo "  ── Binaires QE ──"
QE_BIN="${QE_BIN_DIR:-$HERE/bin}"
# shellcheck disable=SC1091
source "$HERE/scripts/supra_qe_bins.sh" 2>/dev/null || true
for prog in "${SUPRA_QE_BINS_REQUIRED[@]:-pw.x ph.x q2r.x matdyn.x}"; do
    if [[ -x "$QE_BIN/$prog" ]]; then ok "$prog"; else err "$prog manquant dans $QE_BIN"; fi
done

# ── Sécurité LAN ─────────────────────────────────────────────────────────
echo ""
echo "  ── Sécurité API (autre PC / réseau) ──"
if [[ "${SUPRA_QE_HOST:-127.0.0.1}" == "0.0.0.0" || "${SUPRA_QE_HOST:-}" == "::" ]]; then
    if [[ "${SUPRA_ALLOW_LAN:-}" =~ ^(1|true|yes|on)$ ]]; then
        ok "SUPRA_ALLOW_LAN actif"
    else
        err "HOST réseau sans SUPRA_ALLOW_LAN=1 → l’API restera sur 127.0.0.1"
    fi
    if [[ -n "${SUPRA_API_TOKEN:-}" ]]; then
        ok "SUPRA_API_TOKEN défini (obligatoire en LAN)"
    else
        err "SUPRA_API_TOKEN manquant avec écoute réseau — voir docs/AUTRE_PC.md"
    fi
else
    ok "API locale (${SUPRA_QE_HOST:-127.0.0.1})"
fi

# ── API /health ──────────────────────────────────────────────────────────
echo ""
echo "  ── API en ligne ──"
PY="$HERE/.venv/bin/python"
[[ -x "$PY" ]] || PY="python3"

if curl -fs "http://$HEALTH_HOST:$PORT/health" -o /tmp/supra_health_$$.json 2>/dev/null; then
    ok "/health joignable sur http://$HEALTH_HOST:$PORT"
    "$PY" - <<'PY' /tmp/supra_health_$$.json
import json, sys
with open(sys.argv[1], encoding="utf-8") as f:
    h = json.load(f)
print(f"    version     : {h.get('version', '?')}")
print(f"    status      : {h.get('status', '?')}")
print(f"    outputs_dir : {h.get('outputs_dir', '?')}")
st = (h.get("storage") or {}).get("outputs") or {}
if st.get("disk_free_gb") is not None:
    print(f"    disque out  : {st.get('disk_free_gb')} Go libres / {st.get('disk_total_gb')} Go")
print(f"    classic QE  : {(h.get('qe') or {}).get('classic_ok')}")
PY
    rm -f /tmp/supra_health_$$.json

    if [[ "$MODE_TRANSFERT" -eq 0 ]]; then
        TOKEN_HDR=()
        if [[ -n "${SUPRA_API_TOKEN:-}" ]]; then
            TOKEN_HDR=(-H "X-Supra-Token: ${SUPRA_API_TOKEN}")
        fi
        if curl -fs "${TOKEN_HDR[@]}" "http://$HEALTH_HOST:$PORT/api/diagnostics" \
            -o /tmp/supra_diag_$$.json 2>/dev/null; then
            n=$("$PY" -c "import json; print(len(json.load(open('/tmp/supra_diag_$$.json'))['api_routes']))")
            ok "/api/diagnostics — $n routes documentées"
            rm -f /tmp/supra_diag_$$.json
        else
            warn "/api/diagnostics injoignable (token ou API arrêtée ?)"
        fi
    fi
else
    err "/health injoignable — ./DEMARRER.sh puis relance l’audit"
fi

# ── pytest ───────────────────────────────────────────────────────────────
if [[ "$RUN_PYTEST" -eq 1 && "$MODE_TRANSFERT" -eq 0 ]]; then
    echo ""
    echo "  ── Tests automatisés ──"
    if [[ -x "$HERE/.venv/bin/pytest" ]]; then
        if "$HERE/.venv/bin/pytest" \
            tests/test_api_smoke.py \
            tests/test_api_security.py \
            tests/test_api_endpoints.py \
            tests/test_ph_timing.py -q --tb=no 2>&1 | tail -5; then
            ok "pytest (smoke + sécurité + endpoints + timing ph)"
        else
            err "pytest en échec"
        fi
    else
        warn "venv/pytest absent — ./configurer.sh"
    fi
    if command -v node >/dev/null 2>&1; then
        for t in tests/test_ph_timing.js tests/test_step_state.js; do
            if node "$HERE/$t" >/dev/null 2>&1; then
                ok "node $t"
            else
                err "node $t en échec"
            fi
        done
    else
        warn "node absent — tests interface (timing, états) non joués"
    fi
fi

# ── Intégrité transfert ──────────────────────────────────────────────────
echo ""
echo "  ── Fichiers critiques (transfert) ──"
REQUIRED=(
    api/supra_api.py api/supra_results.py
    interface/Interface_Supra_QE.html
    DEMARRER.sh configurer.sh AUTO_TRANSFERT.sh EMBALLER.sh
    docs/AUTRE_PC.md
)
# Modules JS réellement chargés par la page : un module manquant après
# transfert casse l'interface au chargement (ex. SupraStepState non défini).
if [[ -f "$HERE/interface/Interface_Supra_QE.html" ]]; then
    while IFS= read -r js; do
        [[ -n "$js" ]] && REQUIRED+=("interface/$js")
    done < <(grep -o 'src="[^"]*\.js[^"]*"' "$HERE/interface/Interface_Supra_QE.html" \
             | sed -e 's/^src="//' -e 's/"$//' -e 's/?.*$//' \
             | grep -v '^http' | sort -u)
fi
for f in "${REQUIRED[@]}"; do
    [[ -f "$HERE/$f" ]] && ok "$f" || err "$f manquant"
done

echo ""
if [[ "$FAIL" -eq 0 ]]; then
    echo "  ┌────────────────────────────────────────────────────────────┐"
    echo "  │  Audit terminé — OK                                        │"
    echo "  └────────────────────────────────────────────────────────────┘"
    echo ""
    exit 0
fi
echo "  ┌────────────────────────────────────────────────────────────┐"
echo "  │  Audit terminé — anomalies détectées (voir ci-dessus)      │"
echo "  └────────────────────────────────────────────────────────────┘"
echo ""
exit 1